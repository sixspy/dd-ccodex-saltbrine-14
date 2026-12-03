"""结晶出盐分级证。"""
from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional

from backend.identity import OperatorProfile
from backend.policy import DUAL_SHADOW_TOLERANCE_TON, BrinePolicy, PolicyViolation
from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore


def _cert_code() -> str:
    return "CERT-" + secrets.token_hex(4).upper()


class CrystalGradeFlow(StoreBindingMixin):
    def __init__(self, store: Optional[SaltbrineStore] = None, policy: Optional[BrinePolicy] = None) -> None:
        super().__init__(store)
        self._policy_override = policy

    @property
    def policy(self) -> BrinePolicy:
        if self._policy_override is not None:
            return self._policy_override
        return BrinePolicy(self.store)

    def list_certs(self, only_qualified: bool = False, limit: int = 60) -> List[Dict[str, Any]]:
        sql = """
            SELECT g.*, s.seal_code, s.sealed_brix
            FROM sb_crystal_grade g
            JOIN sb_brine_seal s ON s.id=g.brine_seal_id
            WHERE g.voided=0
        """
        params: List[Any] = []
        if only_qualified:
            sql += " AND g.qualified=1"
        sql += " ORDER BY g.issued_at DESC LIMIT ?"
        params.append(limit)
        return self.store.fetch_all(sql, tuple(params))

    def get_cert(self, cert_id: int) -> Optional[Dict[str, Any]]:
        return self.store.fetch_one(
            """
            SELECT g.*, s.seal_code, s.status AS seal_status
            FROM sb_crystal_grade g
            JOIN sb_brine_seal s ON s.id=g.brine_seal_id
            WHERE g.id=?
            """,
            (cert_id,),
        )

    def issue_formal_grade(
        self,
        actor: OperatorProfile,
        brine_seal_id: int,
        grade_class: str,
        net_ton: float,
        moisture_pct: float,
    ) -> Dict[str, Any]:
        self.policy.assert_sealed_for_grade(brine_seal_id)
        qualified = self.policy.evaluate_grade_quality(moisture_pct, net_ton, grade_class)
        if not qualified:
            raise PolicyViolation(
                "GRADE_QUALITY",
                "分级指标未达标，不能签发合格正式分级证",
            )
        code = _cert_code()
        issued = self.store.now_iso()
        cid = self.store.execute(
            """
            INSERT INTO sb_crystal_grade(
                cert_code, brine_seal_id, grade_class, net_ton, moisture_pct,
                issued_at, issuer, qualified, voided
            ) VALUES (?,?,?,?,?,?,?,1,0)
            """,
            (
                code,
                brine_seal_id,
                grade_class,
                net_ton,
                moisture_pct,
                issued,
                actor.display_name,
            ),
        )
        self.store.audit(
            "issue_grade",
            "crystal_grade",
            cid,
            actor.username,
            {"cert_code": code, "grade_class": grade_class, "net_ton": net_ton},
        )
        return self.get_cert(cid) or {}

    def try_draft_without_seal(
        self,
        actor: OperatorProfile,
        brine_seal_id: int,
        grade_class: str,
        net_ton: float,
        moisture_pct: float,
    ) -> Dict[str, Any]:
        """仅用于前端演示被挡路径；绝不写入未封存快照的分级证。"""
        seal = self.store.fetch_one("SELECT status FROM sb_brine_seal WHERE id=?", (brine_seal_id,))
        if not seal:
            raise PolicyViolation("SEAL_MISSING", "快照不存在")
        if seal["status"] != "sealed":
            raise PolicyViolation("SEAL_NOT_SEALED", "未封存卤度快照禁止出正式分级证")
        return self.issue_formal_grade(actor, brine_seal_id, grade_class, net_ton, moisture_pct)

    def void_cert(self, actor: OperatorProfile, cert_id: int, reason: str) -> Dict[str, Any]:
        cert = self.get_cert(cert_id)
        if not cert:
            raise PolicyViolation("CERT_MISSING", "分级证不存在")
        mound = self.store.fetch_one("SELECT id FROM sb_salt_mound WHERE grade_cert_id=?", (cert_id,))
        if mound:
            raise PolicyViolation("CERT_HAS_MOUND", "已入库堆坨，禁止作废分级证")
        self.store.execute("UPDATE sb_crystal_grade SET voided=1, qualified=0 WHERE id=?", (cert_id,))
        self.store.audit("void_cert", "crystal_grade", cert_id, actor.username, {"reason": reason})
        return self.get_cert(cert_id) or {}

    def dual_shadow_lamp_audit(self, limit: int = 60) -> List[Dict[str, Any]]:
        """只核双影是否误抬合格灯；本枪不改证态（只读，绝不动 qualified/voided）。"""
        rows = self.store.fetch_all(
            """
            SELECT g.id AS cert_id, g.cert_code, g.qualified, g.voided,
                   m.id AS mound_id, m.mound_code, m.stacked_ton, m.remain_ton, m.scale_state,
                   COALESCE((
                       SELECT SUM(s.ship_ton) FROM sb_shipment s WHERE s.mound_id=m.id
                   ), 0) AS shipped_ton
            FROM sb_crystal_grade g
            JOIN sb_salt_mound m ON m.grade_cert_id=g.id
            WHERE g.voided=0
            ORDER BY g.id DESC LIMIT ?
            """,
            (limit,),
        )
        for row in rows:
            drift = round(row["stacked_ton"] - row["remain_ton"] - row["shipped_ton"], 6)
            row["shadow_drift_ton"] = drift
            row["lamp_misraised"] = bool(row["qualified"]) and abs(drift) > DUAL_SHADOW_TOLERANCE_TON
        return rows