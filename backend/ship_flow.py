"""发运扣坨余盐。"""
from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional

from backend.identity import OperatorProfile
from backend.mutex import ResourceMutex
from backend.policy import BrinePolicy, PolicyViolation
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
    ) -> None:
        super().__init__(store)
        self._policy_override = policy
        self._mutex_override = mutex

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

    def list_shipments(self, limit: int = 60) -> List[Dict[str, Any]]:
        return self.store.fetch_all(
            """
            SELECT sh.*, m.mound_code, m.remain_ton AS mound_remain, g.cert_code
            FROM sb_shipment sh
            JOIN sb_salt_mound m ON m.id=sh.mound_id
            JOIN sb_crystal_grade g ON g.id=sh.grade_cert_id
            ORDER BY sh.shipped_at DESC LIMIT ?
            """,
            (limit,),
        )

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
        cert = self.policy.assert_grade_qualified_for_ship(mound["grade_cert_id"])
        lock_key = f"mound:{mound_id}"
        if not self.mutex.acquire(lock_key, actor.username, ttl_seconds=15):
            raise PolicyViolation("MOUND_LOCKED", "堆坨正在被其它发运占用")
        try:
            fresh = self.store.fetch_one(
                "SELECT remain_ton, grade_cert_id FROM sb_salt_mound WHERE id=?",
                (mound_id,),
            )
            if not fresh or ship_ton > fresh["remain_ton"] + 1e-6:
                raise PolicyViolation("SHIP_RACE", "余盐已变化，请刷新后重试")
            self.policy.assert_grade_qualified_for_ship(fresh["grade_cert_id"])
            code = _ship_code()
            shipped_at = self.store.now_iso()
            new_remain = round(fresh["remain_ton"] - ship_ton, 4)
            with self.store.transaction() as conn:
                conn.execute(
                    "UPDATE sb_salt_mound SET remain_ton=? WHERE id=?",
                    (new_remain, mound_id),
                )
                cur = conn.execute(
                    """
                    INSERT INTO sb_shipment(
                        ship_code, mound_id, grade_cert_id, ship_ton, consignee,
                        shipped_at, dispatcher
                    ) VALUES (?,?,?,?,?,?,?)
                    """,
                    (
                        code,
                        mound_id,
                        fresh["grade_cert_id"],
                        ship_ton,
                        consignee,
                        shipped_at,
                        actor.display_name,
                    ),
                )
                ship_id = int(cur.lastrowid)
            self.store.audit(
                "ship_deduct",
                "shipment",
                ship_id,
                actor.username,
                {"ship_code": code, "ship_ton": ship_ton, "remain": new_remain},
            )
            out = self.get_shipment(ship_id) or {}
            out["mound_remain_after"] = new_remain
            return out
        finally:
            self.mutex.release(lock_key, actor.username)