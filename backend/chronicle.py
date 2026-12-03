"""业务时间线与审计只读查询。"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore


class ChronicleService(StoreBindingMixin):
    def __init__(self, store: Optional[SaltbrineStore] = None) -> None:
        super().__init__(store)

    def recent_audits(self, limit: int = 40) -> List[Dict[str, Any]]:
        rows = self.store.fetch_all(
            """
            SELECT id, action, entity, entity_id, actor, detail_json, logged_at
            FROM sb_audit_trail
            ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        )
        for row in rows:
            try:
                row["detail"] = json.loads(row.pop("detail_json", "{}"))
            except json.JSONDecodeError:
                row["detail"] = {}
        return rows

    def chain_health(self) -> Dict[str, Any]:
        stats = {
            "tide": self.store.fetch_one("SELECT COUNT(*) AS c FROM sb_tide_ledger")["c"],
            "evap": self.store.fetch_one("SELECT COUNT(*) AS c FROM sb_evap_reading")["c"],
            "sealed": self.store.fetch_one(
                "SELECT COUNT(*) AS c FROM sb_brine_seal WHERE status='sealed'"
            )["c"],
            "grades_ok": self.store.fetch_one(
                "SELECT COUNT(*) AS c FROM sb_crystal_grade WHERE qualified=1 AND voided=0"
            )["c"],
            "mounds": self.store.fetch_one("SELECT COUNT(*) AS c FROM sb_salt_mound")["c"],
            "ships": self.store.fetch_one("SELECT COUNT(*) AS c FROM sb_shipment")["c"],
        }
        violations: List[str] = []
        orphan_evap = self.store.fetch_one(
            """
            SELECT COUNT(*) AS c FROM sb_evap_reading e
            LEFT JOIN sb_brine_seal s ON s.evap_reading_id=e.id AND s.status='sealed'
            WHERE s.id IS NULL
            """
        )["c"]
        if orphan_evap:
            violations.append(f"仍有 {orphan_evap} 条蒸发采集未封存")
        unqualified_grades = self.store.fetch_one(
            "SELECT COUNT(*) AS c FROM sb_crystal_grade WHERE qualified=0 AND voided=0"
        )["c"]
        if unqualified_grades:
            violations.append(f"存在 {unqualified_grades} 张不合格分级证")
        return {"stats": stats, "violations": violations, "healthy": len(violations) == 0}

    def describe_mound(self, mound_id: int) -> Optional[Dict[str, Any]]:
        mound = self.store.fetch_one(
            """
            SELECT m.*, g.cert_code, g.grade_class, g.qualified,
                   s.seal_code, e.pool_code
            FROM sb_salt_mound m
            JOIN sb_crystal_grade g ON g.id=m.grade_cert_id
            JOIN sb_brine_seal s ON s.id=g.brine_seal_id
            JOIN sb_evap_reading e ON e.id=s.evap_reading_id
            WHERE m.id=?
            """,
            (mound_id,),
        )
        if not mound:
            return None
        ships = self.store.fetch_all(
            "SELECT ship_code, ship_ton, consignee, shipped_at FROM sb_shipment WHERE mound_id=?",
            (mound_id,),
        )
        mound["shipments"] = ships
        return mound