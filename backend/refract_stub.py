"""外置折光盐度计空桩 — 未接通不得使用缓存顶替。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class RefractProbeState:
    connected: bool = False
    last_error: str = ""
    cable_id: str = ""
    firmware: str = ""


class RefractometerStub:
    """模拟 RS485 折光仪驱动；默认未接线。"""

    def __init__(self) -> None:
        self.state = RefractProbeState()
        self._last_live_brix: Optional[float] = None
        self._history: List[Dict[str, Any]] = []

    def connect(self, cable_id: str) -> Dict[str, Any]:
        if not cable_id:
            return {"ok": False, "reason": "线束编号为空"}
        self.state.connected = True
        self.state.cable_id = cable_id
        self.state.firmware = "RFX-0.0-stub"
        self.state.last_error = ""
        return {"ok": True, "cable_id": cable_id, "firmware": self.state.firmware}

    def disconnect(self) -> None:
        self.state.connected = False
        self.state.cable_id = ""
        self.state.last_error = "已断开"

    def read_live_brix(self, allow_cache: bool = False) -> Dict[str, Any]:
        if not self.state.connected:
            if allow_cache and self._last_live_brix is not None:
                return {
                    "ok": False,
                    "source": "cache_forbidden",
                    "reason": "折光仪未接通，禁止使用缓存顶替",
                }
            return {"ok": False, "source": "disconnected", "reason": "折光仪未接通"}
        simulated = 20.5 + (len(self._history) % 7) * 0.3
        self._last_live_brix = simulated
        payload = {
            "ok": True,
            "source": "live",
            "brix": round(simulated, 2),
            "cable_id": self.state.cable_id,
        }
        self._history.append(payload)
        return payload

    def status(self) -> Dict[str, Any]:
        return {
            "connected": self.state.connected,
            "cable_id": self.state.cable_id,
            "firmware": self.state.firmware,
            "last_error": self.state.last_error,
            "has_cache": self._last_live_brix is not None,
            "cache_usable": False,
        }

    def reset_for_tests(self) -> None:
        self.state = RefractProbeState()
        self._last_live_brix = None
        self._history.clear()


_GLOBAL_STUB = RefractometerStub()


def get_refract_stub() -> RefractometerStub:
    return _GLOBAL_STUB