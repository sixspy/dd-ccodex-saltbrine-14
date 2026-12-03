"""堆坨入库。"""
from __future__ import annotations

import secrets
import sqlite3
from typing import Any, Dict, List, Optional

from backend.identity import OperatorProfile
from backend.policy import DUAL_SHADOW_TOLERANCE_TON, BrinePolicy, PolicyViolation
from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore


def _mound_code() -> str:
    return "MOUND-" + secrets.token_hex(4).upper()


class SaltMoundFlow(StoreBindingMixin):
    def __init__(self, store: Optional[SaltbrineStore] = None, policy: Optional[BrinePolicy] = None) -> None:
        super().__init__(store)
        self._policy_override = policy

    @property
    def policy(self) -> BrinePolicy:
        if self._policy_override is not None:
            return self._policy_override
        return BrinePolicy(self.store)

    def list_mounds(self, limit: int = 60) -> List[Dict[str, Any]]:
        rows = self.store.fetch_all(
            """
            SELECT m.*, g.cert_code, g.grade_class,
                   ROUND(m.stacked_ton - m.remain_ton - COALESCE((
                       SELECT SUM(s.ship_ton) FROM sb_shipment s WHERE s.mound_id=m.id
                   ), 0), 6) AS shadow_drift_ton
            FROM sb_salt_mound m
            JOIN sb_crystal_grade g ON g.id=m.grade_cert_id
            ORDER BY m.stacked_at DESC LIMIT ?
            """,
            (limit,),
        )
        for row in rows:
            row["dual_shadow_ok"] = abs(row["shadow_drift_ton"] or 0) <= DUAL_SHADOW_TOLERANCE_TON
        return rows

    def get_mound(self, mound_id: int) -> Optional[Dict[str, Any]]:
        return self.store.fetch_one(
            """
            SELECT m.*, g.cert_code, g.qualified
            FROM sb_salt_mound m
            JOIN sb_crystal_grade g ON g.id=m.grade_cert_id
            WHERE m.id=?
            """,
            (mound_id,),
        )

    def stack_into_yard(
        self,
        actor: OperatorProfile,
        grade_cert_id: int,
        yard_slot: str,
        stacked_ton: float,
    ) -> Dict[str, Any]:
        cert = self.policy.assert_grade_qualified_for_stack(grade_cert_id)
        if stacked_ton <= 0 or stacked_ton > cert["net_ton"] + 1e-6:
            raise PolicyViolation("STACK_TON", "堆坨吨数须为正且不超过分级证净重")
        dup = self.store.fetch_one(
            "SELECT id FROM sb_salt_mound WHERE grade_cert_id=?",
            (grade_cert_id,),
        )
        if dup:
            raise PolicyViolation("STACK_DUP", "该分级证已堆坨")
        code = _mound_code()
        stacked_at = self.store.now_iso()
        mid = self.store.execute(
            """
            INSERT INTO sb_salt_mound(
                mound_code, yard_slot, grade_cert_id, stacked_ton, remain_ton,
                stacked_at, stacker
            ) VALUES (?,?,?,?,?,?,?)
            """,
            (
                code,
                yard_slot.strip().upper(),
                grade_cert_id,
                stacked_ton,
                stacked_ton,
                stacked_at,
                actor.display_name,
            ),
        )
        self.store.audit(
            "stack_mound",
            "salt_mound",
            mid,
            actor.username,
            {"mound_code": code, "yard_slot": yard_slot, "ton": stacked_ton},
        )
        return self.get_mound(mid) or {}

    def yard_inventory(self) -> List[Dict[str, Any]]:
        return self.store.fetch_all(
            """
            SELECT yard_slot,
                   COUNT(*) AS mound_count,
                   SUM(remain_ton) AS total_remain,
                   SUM(stacked_ton) AS total_stacked
            FROM sb_salt_mound
            GROUP BY yard_slot
            ORDER BY yard_slot
            """
        )

    def apply_remain_deduction(
        self, conn: sqlite3.Connection, mound_id: int, ship_ton: float
    ) -> float:
        """堆坨台账服务落笔：在调用方同一事务内扣减木尺余盐。

        条件 UPDATE 自带对账守卫（remain_ton 须仍是读到的值、秤须已校准），
        争用或停秤时一行也落不下，交由外层事务整体回滚。
        """
        row = conn.execute(
            "SELECT remain_ton, scale_state FROM sb_salt_mound WHERE id=?",
            (mound_id,),
        ).fetchone()
        if not row:
            raise PolicyViolation("MOUND_MISSING", "堆坨不存在")
        if row["scale_state"] != "calibrated":
            raise PolicyViolation("SCALE_HALTED", "已停秤待修，缺同源刻度禁止出库")
        new_remain = round(row["remain_ton"] - ship_ton, 4)
        if new_remain < -1e-6:
            raise PolicyViolation("SHIP_OVER", "发运吨数超过坨内余盐")
        cur = conn.execute(
            """
            UPDATE sb_salt_mound SET remain_ton=?
            WHERE id=? AND remain_ton=? AND scale_state='calibrated'
            """,
            (new_remain, mound_id, row["remain_ton"]),
        )
        if cur.rowcount != 1:
            raise PolicyViolation("SHIP_RACE", "余盐已变化，请刷新后重试")
        return new_remain

    def dual_shadow_report(self, mound_id: int) -> Dict[str, Any]:
        """双影对照：木尺（remain_ton）对吊秤（入库吨 − Σ发运吨）。

        脏行须能指出先写方：drift>0 堆坨栏先写（多扣漏记），
        drift<0 出库栏先写（发运超记）。
        """
        mound = self.store.fetch_one("SELECT * FROM sb_salt_mound WHERE id=?", (mound_id,))
        if not mound:
            raise PolicyViolation("MOUND_MISSING", "堆坨不存在")
        shipped = self.store.fetch_one(
            "SELECT COALESCE(SUM(ship_ton),0) AS s FROM sb_shipment WHERE mound_id=?",
            (mound_id,),
        )["s"]
        deducted = round(mound["stacked_ton"] - mound["remain_ton"], 6)
        drift = round(deducted - shipped, 6)
        dirty = abs(drift) > DUAL_SHADOW_TOLERANCE_TON
        first_writer: Optional[str] = None
        if dirty:
            first_writer = "mound" if drift > 0 else "ship"
        return {
            "mound_id": mound_id,
            "mound_code": mound["mound_code"],
            "stacked_ton": mound["stacked_ton"],
            "remain_ton": mound["remain_ton"],
            "shipped_ton": shipped,
            "deducted_ton": deducted,
            "drift_ton": drift,
            "tolerance_ton": DUAL_SHADOW_TOLERANCE_TON,
            "dirty": dirty,
            "first_writer": first_writer,
            "scale_state": mound["scale_state"],
            "scale_note": mound["scale_note"],
        }

    def halt_scale(
        self, actor: OperatorProfile, mound_id: int, report: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """木尺与廊柱刻度差超半斤：停秤并报修，报修入编年。"""
        rep = report or self.dual_shadow_report(mound_id)
        note = f"木尺吊秤差 {rep['drift_ton']} 吨超半斤，停秤报修"
        self.store.execute(
            "UPDATE sb_salt_mound SET scale_state='halted', scale_note=? WHERE id=?",
            (note, mound_id),
        )
        self.store.audit(
            "scale_halt_repair",
            "salt_mound",
            mound_id,
            actor.username,
            {
                "action": "停秤报修",
                "drift_ton": rep["drift_ton"],
                "first_writer": rep["first_writer"],
                "tolerance_ton": rep["tolerance_ton"],
            },
        )
        return self.get_mound(mound_id) or {}

    def calibrate_dual_shadow(
        self, actor: OperatorProfile, mound_id: int, note: str = ""
    ) -> Dict[str, Any]:
        """刮净秤砣结盐再校零：木尺回到吊秤实绩，二次校零记录入编年。"""
        before = self.dual_shadow_report(mound_id)
        target = round(before["stacked_ton"] - before["shipped_ton"], 4)
        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE sb_salt_mound SET remain_ton=?, scale_state='calibrated', scale_note=? WHERE id=?",
                (target, f"已刮净校零 {note}".strip(), mound_id),
            )
        self.store.audit(
            "scale_scrape",
            "salt_mound",
            mound_id,
            actor.username,
            {
                "action": "刮净秤砣结盐",
                "old_remain": before["remain_ton"],
                "new_remain": target,
                "drift_before": before["drift_ton"],
            },
        )
        first = self.dual_shadow_report(mound_id)
        self.store.audit(
            "scale_zero_first",
            "salt_mound",
            mound_id,
            actor.username,
            {"action": "校零一", "drift_ton": first["drift_ton"], "ok": not first["dirty"]},
        )
        second = self.dual_shadow_report(mound_id)
        self.store.audit(
            "scale_zero_second",
            "salt_mound",
            mound_id,
            actor.username,
            {"action": "二次校零", "drift_ton": second["drift_ton"], "ok": not second["dirty"]},
        )
        if second["dirty"]:
            raise PolicyViolation("SCALE_ZERO_FAIL", "二次校零未归零，禁止出库")
        return second