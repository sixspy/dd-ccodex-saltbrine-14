"""堆坨入库。"""
from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional

from backend.identity import OperatorProfile
from backend.policy import BrinePolicy, PolicyViolation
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
        return self.store.fetch_all(
            """
            SELECT m.*, g.cert_code, g.grade_class
            FROM sb_salt_mound m
            JOIN sb_crystal_grade g ON g.id=m.grade_cert_id
            ORDER BY m.stacked_at DESC LIMIT ?
            """,
            (limit,),
        )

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