"""纳潮池账登记。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.identity import OperatorProfile
from backend.policy import BrinePolicy, PolicyViolation
from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore


class TideLedgerFlow(StoreBindingMixin):
    def __init__(self, store: Optional[SaltbrineStore] = None, policy: Optional[BrinePolicy] = None) -> None:
        super().__init__(store)
        self._policy_override = policy

    @property
    def policy(self) -> BrinePolicy:
        if self._policy_override is not None:
            return self._policy_override
        return BrinePolicy(self.store)

    def list_ledgers(self, pond_code: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        if pond_code:
            return self.store.fetch_all(
                """
                SELECT * FROM sb_tide_ledger
                WHERE pond_code LIKE ?
                ORDER BY tide_date DESC, id DESC LIMIT ?
                """,
                (f"{pond_code}%", limit),
            )
        return self.store.fetch_all(
            "SELECT * FROM sb_tide_ledger ORDER BY tide_date DESC, id DESC LIMIT ?",
            (limit,),
        )

    def get_ledger(self, ledger_id: int) -> Optional[Dict[str, Any]]:
        return self.store.fetch_one("SELECT * FROM sb_tide_ledger WHERE id=?", (ledger_id,))

    def register_tide(
        self,
        actor: OperatorProfile,
        pond_code: str,
        tide_date: str,
        inflow_cubic: float,
        salinity_start: float,
        salinity_end: float,
        note: str = "",
    ) -> Dict[str, Any]:
        if not pond_code or len(pond_code) < 3:
            raise PolicyViolation("POND_CODE", "纳潮池编码过短")
        if inflow_cubic <= 0:
            raise PolicyViolation("INFLOW", "进潮水量须大于零")
        self.policy.tide_salinity_monotone(salinity_start, salinity_end)
        created = self.store.now_iso()
        lid = self.store.execute(
            """
            INSERT INTO sb_tide_ledger(
                pond_code, tide_date, inflow_cubic, salinity_start, salinity_end,
                recorder, note, created_at
            ) VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                pond_code.strip().upper(),
                tide_date,
                inflow_cubic,
                salinity_start,
                salinity_end,
                actor.display_name,
                note,
                created,
            ),
        )
        self.store.audit(
            "register_tide",
            "tide_ledger",
            lid,
            actor.username,
            {"pond_code": pond_code, "inflow_cubic": inflow_cubic},
        )
        return self.get_ledger(lid) or {}

    def summarize_pond(self, pond_code: str) -> Dict[str, Any]:
        rows = self.store.fetch_all(
            """
            SELECT COUNT(*) AS cnt,
                   COALESCE(SUM(inflow_cubic),0) AS total_inflow,
                   COALESCE(AVG(salinity_end),0) AS avg_salinity
            FROM sb_tide_ledger WHERE pond_code=?
            """,
            (pond_code,),
        )
        base = rows[0] if rows else {"cnt": 0, "total_inflow": 0, "avg_salinity": 0}
        latest = self.store.fetch_one(
            "SELECT * FROM sb_tide_ledger WHERE pond_code=? ORDER BY id DESC LIMIT 1",
            (pond_code,),
        )
        return {"pond_code": pond_code, "stats": base, "latest": latest}

    def ponds_catalog(self) -> List[Dict[str, Any]]:
        return self.store.fetch_all(
            """
            SELECT pond_code,
                   COUNT(*) AS records,
                   MAX(tide_date) AS last_tide_date
            FROM sb_tide_ledger
            GROUP BY pond_code
            ORDER BY pond_code
            """
        )