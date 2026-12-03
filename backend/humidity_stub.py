"""滩面湿度仪空桩 — 未接通不得使用缓存顶替。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class HumidityProbeState:
    paired: bool = False
    sensor_sn: str = ""
    battery_pct: int = 0


class BeachHumidityStub:
    def __init__(self) -> None:
        self.state = HumidityProbeState()
        self._last_pct: Optional[float] = None
        self._samples: List[Dict[str, Any]] = []

    def pair(self, sensor_sn: str) -> Dict[str, Any]:
        if len(sensor_sn) < 6:
            return {"ok": False, "reason": "传感器序列号格式不符"}
        self.state.paired = True
        self.state.sensor_sn = sensor_sn
        self.state.battery_pct = 72
        return {"ok": True, "sensor_sn": sensor_sn, "battery_pct": self.state.battery_pct}

    def unpair(self) -> None:
        self.state = HumidityProbeState()

    def read_surface_humidity(self, allow_stale: bool = False) -> Dict[str, Any]:
        if not self.state.paired:
            if allow_stale and self._last_pct is not None:
                return {
                    "ok": False,
                    "source": "stale_forbidden",
                    "reason": "湿度仪未接通，禁止使用陈旧缓存",
                }
            return {"ok": False, "source": "unpaired", "reason": "湿度仪未配对"}
        value = 48.0 + (len(self._samples) % 5) * 1.2
        self._last_pct = value
        out = {
            "ok": True,
            "source": "live",
            "humidity_pct": round(value, 1),
            "sensor_sn": self.state.sensor_sn,
        }
        self._samples.append(out)
        return out

    def status(self) -> Dict[str, Any]:
        return {
            "paired": self.state.paired,
            "sensor_sn": self.state.sensor_sn,
            "battery_pct": self.state.battery_pct,
            "has_stale": self._last_pct is not None,
            "stale_usable": False,
        }

    def reset_for_tests(self) -> None:
        self.state = HumidityProbeState()
        self._last_pct = None
        self._samples.clear()


_GLOBAL_HUM = BeachHumidityStub()


def get_humidity_stub() -> BeachHumidityStub:
    return _GLOBAL_HUM