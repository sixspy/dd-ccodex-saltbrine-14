"""蒸发池卤度采集。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.humidity_stub import get_humidity_stub
from backend.identity import OperatorProfile
from backend.policy import BrinePolicy, PolicyViolation
from backend.refract_stub import get_refract_stub
from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore


class EvaporateReadingFlow(StoreBindingMixin):
    def __init__(self, store: Optional[SaltbrineStore] = None, policy: Optional[BrinePolicy] = None) -> None:
        super().__init__(store)
        self._policy_override = policy

    @property
    def policy(self) -> BrinePolicy:
        if self._policy_override is not None:
            return self._policy_override
        return BrinePolicy(self.store)

    def list_readings(self, pool_code: Optional[str] = None, limit: int = 80) -> List[Dict[str, Any]]:
        if pool_code:
            return self.store.fetch_all(
                """
                SELECT e.*, t.pond_code AS tide_pond
                FROM sb_evap_reading e
                LEFT JOIN sb_tide_ledger t ON t.id=e.tide_ledger_id
                WHERE e.pool_code LIKE ?
                ORDER BY e.sampled_at DESC LIMIT ?
                """,
                (f"{pool_code}%", limit),
            )
        return self.store.fetch_all(
            """
            SELECT e.*, t.pond_code AS tide_pond
            FROM sb_evap_reading e
            LEFT JOIN sb_tide_ledger t ON t.id=e.tide_ledger_id
            ORDER BY e.sampled_at DESC LIMIT ?
            """,
            (limit,),
        )

    def get_reading(self, reading_id: int) -> Optional[Dict[str, Any]]:
        return self.store.fetch_one(
            """
            SELECT e.*, t.pond_code AS tide_pond
            FROM sb_evap_reading e
            LEFT JOIN sb_tide_ledger t ON t.id=e.tide_ledger_id
            WHERE e.id=?
            """,
            (reading_id,),
        )

    def sample_manual(
        self,
        actor: OperatorProfile,
        pool_code: str,
        brix_value: float,
        surface_temp_c: float,
        humidity_pct: Optional[float],
        tide_ledger_id: Optional[int],
    ) -> Dict[str, Any]:
        self.policy.evap_brix_range(brix_value)
        self.policy.link_tide_to_evap(tide_ledger_id, pool_code)
        sampled = self.store.now_iso()
        rid = self.store.execute(
            """
            INSERT INTO sb_evap_reading(
                pool_code, sampled_at, brix_value, surface_temp_c, humidity_pct,
                refract_source, operator_name, tide_ledger_id, humidity_source
            ) VALUES (?,?,?,?,?,'manual',?,?, 'manual')
            """,
            (
                pool_code.strip().upper(),
                sampled,
                brix_value,
                surface_temp_c,
                humidity_pct,
                actor.display_name,
                tide_ledger_id,
            ),
        )
        self.store.audit(
            "evap_manual",
            "evap_reading",
            rid,
            actor.username,
            {"pool_code": pool_code, "brix": brix_value},
        )
        return self.get_reading(rid) or {}

    def sample_from_refract_live(
        self,
        actor: OperatorProfile,
        pool_code: str,
        surface_temp_c: float,
        tide_ledger_id: Optional[int],
        include_humidity: bool = False,
    ) -> Dict[str, Any]:
        stub = get_refract_stub()
        live = stub.read_live_brix(allow_cache=False)
        if not live.get("ok"):
            raise PolicyViolation("REFRACT_OFF", live.get("reason", "折光仪读数失败"))
        brix = float(live["brix"])
        humidity_pct = None
        humidity_source = "none"
        if include_humidity:
            hstub = get_humidity_stub()
            hres = hstub.read_surface_humidity(allow_stale=False)
            if not hres.get("ok"):
                raise PolicyViolation("HUMIDITY_OFF", hres.get("reason", "湿度仪读数失败"))
            humidity_pct = float(hres["humidity_pct"])
            humidity_source = "live"
        self.policy.evap_brix_range(brix)
        self.policy.link_tide_to_evap(tide_ledger_id, pool_code)
        sampled = self.store.now_iso()
        rid = self.store.execute(
            """
            INSERT INTO sb_evap_reading(
                pool_code, sampled_at, brix_value, surface_temp_c, humidity_pct,
                refract_source, operator_name, tide_ledger_id, humidity_source
            ) VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                pool_code.strip().upper(),
                sampled,
                brix,
                surface_temp_c,
                humidity_pct,
                "refract_live",
                actor.display_name,
                tide_ledger_id,
                humidity_source,
            ),
        )
        self.store.audit(
            "evap_refract_live",
            "evap_reading",
            rid,
            actor.username,
            {"pool_code": pool_code, "brix": brix, "humidity": humidity_pct},
        )
        return self.get_reading(rid) or {}

    def pools_without_seal(self) -> List[Dict[str, Any]]:
        return self.store.fetch_all(
            """
            SELECT e.*
            FROM sb_evap_reading e
            LEFT JOIN sb_brine_seal s ON s.evap_reading_id=e.id AND s.status='sealed'
            WHERE s.id IS NULL
            ORDER BY e.sampled_at DESC
            LIMIT 40
            """
        )