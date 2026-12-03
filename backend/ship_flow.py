"""发运扣坨余盐。"""
from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional

from backend.identity import OperatorProfile
from backend.mound_flow import SaltMoundFlow
from backend.mutex import ResourceMutex, dual_write_gate_key
from backend.policy import DUAL_SHADOW_TOLERANCE_TON, BrinePolicy, PolicyViolation
from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore


def _ship_code() -> str:
    return "SHIP-" + secrets.token_hex(4).upper()


class ShipmentFlow(StoreBindingMixin):
    def __init__(
        self,
        store: Optional[SaltbrineStore] = None,
        policy: Optional[BrinePolicy] = None,
        mutex: Optional[ResourceMutex] = None,
        mound_flow: Optional[SaltMoundFlow] = None,
    ) -> None:
        super().__init__(store)
        self._policy_override = policy
        self._mutex_override = mutex
        self._mound_flow_override = mound_flow

    @property
    def policy(self) -> BrinePolicy:
        if self._policy_override is not None:
            return self._policy_override
        return BrinePolicy(self.store)

    @property
    def mutex(self) -> ResourceMutex:
        if self._mutex_override is not None:
            return self._mutex_override
        return ResourceMutex(self.store)

    @property
    def mound_flow(self) -> SaltMoundFlow:
        if self._mound_flow_override is not None:
            return self._mound_flow_override
        return SaltMoundFlow(self.store)

    def list_shipments(self, limit: int = 60) -> List[Dict[str, Any]]:
        rows = self.store.fetch_all(
            """
            SELECT sh.*, m.mound_code, m.scale_state,
                   ROUND(m.stacked_ton - m.remain_ton - COALESCE((
                       SELECT SUM(s2.ship_ton) FROM sb_shipment s2 WHERE s2.mound_id=m.id
                   ), 0), 6) AS shadow_drift_ton,
                   g.cert_code
            FROM sb_shipment sh
            JOIN sb_salt_mound m ON m.id=sh.mound_id
            JOIN sb_crystal_grade g ON g.id=sh.grade_cert_id
            ORDER BY sh.shipped_at DESC, sh.id DESC LIMIT ?
            """,
            (limit,),
        )
        for row in rows:
            # 廊柱刻度漆与堆坨木尺同源：余盐取落笔时木尺读数 remain_after，
            # 不再把坨上当前余盐单读贴在历史发运单上
            row["dual_shadow_ok"] = abs(row["shadow_drift_ton"] or 0) <= DUAL_SHADOW_TOLERANCE_TON
        return rows

    def get_shipment(self, ship_id: int) -> Optional[Dict[str, Any]]:
        return self.store.fetch_one("SELECT * FROM sb_shipment WHERE id=?", (ship_id,))

    def dispatch_deduct(
        self,
        actor: OperatorProfile,
        mound_id: int,
        ship_ton: float,
        consignee: str,
    ) -> Dict[str, Any]:
        mound = self.policy.mound_remain_ok(mound_id, ship_ton)
        self.policy.assert_grade_qualified_for_ship(mound["grade_cert_id"])
        token = secrets.token_hex(8)
        gate_key = dual_write_gate_key(mound_id)
        if not self.mutex.acquire_exclusive(gate_key, actor.username, token, ttl_seconds=15):
            raise PolicyViolation("MOUND_LOCKED", "余盐双写闸被占用：该堆坨正在出库扣减")
        try:
            # 缺同源刻度禁出库：木尺与廊柱刻度差超半斤须停秤并报修
            report = self.mound_flow.dual_shadow_report(mound_id)
            if report["dirty"]:
                self.mound_flow.halt_scale(actor, mound_id, report)
                raise PolicyViolation(
                    "SCALE_DRIFT",
                    "木尺与廊柱刻度差超半斤，已停秤报修，校准复秤前禁止出库",
                )
            # 甲路径：余盐出库与堆坨台账同一数据库事务双写，
            # 分裂则整事务失败，正式出库区零增
            with self.store.transaction() as conn:
                mound_row = conn.execute(
                    "SELECT grade_cert_id FROM sb_salt_mound WHERE id=?",
                    (mound_id,),
                ).fetchone()
                if not mound_row:
                    raise PolicyViolation("MOUND_MISSING", "堆坨不存在")
                self.policy.assert_grade_qualified_for_ship(mound_row["grade_cert_id"])
                new_remain = self.mound_flow.apply_remain_deduction(conn, mound_id, ship_ton)
                code = _ship_code()
                shipped_at = self.store.now_iso()
                cur = conn.execute(
                    """
                    INSERT INTO sb_shipment(
                        ship_code, mound_id, grade_cert_id, ship_ton, consignee,
                        shipped_at, dispatcher, remain_after, shadow_tag
                    ) VALUES (?,?,?,?,?,?,?,?,'dual_atomic')
                    """,
                    (
                        code,
                        mound_id,
                        mound_row["grade_cert_id"],
                        ship_ton,
                        consignee,
                        shipped_at,
                        actor.display_name,
                        new_remain,
                    ),
                )
                ship_id = int(cur.lastrowid)
            self.store.audit(
                "ship_deduct",
                "shipment",
                ship_id,
                actor.username,
                {
                    "ship_code": code,
                    "ship_ton": ship_ton,
                    "remain_after": new_remain,
                    "gate": gate_key,
                    "shadow_tag": "dual_atomic",
                },
            )
            out = self.get_shipment(ship_id) or {}
            out["mound_remain_after"] = new_remain
            return out
        finally:
            self.mutex.release_exclusive(gate_key, actor.username, token)
