"""pytest 夹具。"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.humidity_stub import get_humidity_stub
from backend.identity import IdentityService
from backend.refract_stub import get_refract_stub
from backend.store import SaltbrineStore, set_store
import app as app_module
import backend.ship_flow as ship_flow_module

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "fixtures" / "seed.json"

# 半斤 = 0.25 kg = 0.00025 吨 —— 木尺与廊柱刻度的容差
HALF_JIN_TON = 0.00025


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("SALTBRINE_DB", str(db_file))
    store = SaltbrineStore(str(db_file))
    store.load_seed_file(SEED)
    set_store(store)
    get_refract_stub().reset_for_tests()
    get_humidity_stub().reset_for_tests()
    IdentityService(store).clear_sessions_for_tests()
    with TestClient(app_module.app) as c:
        yield c, store


def login_writer(client: TestClient) -> str:
    r = client.post("/api/auth/login", json={"username": "salter", "password": "brine-demo"})
    assert r.status_code == 200
    token = r.json()["token"]
    client.headers.update({"X-Saltbrine-Token": token})
    return token


@pytest.fixture()
def dual_shadow_outbound(client, monkeypatch):
    """夹具「吊秤与木尺双影出库」——复现 saltbrine-14 事故。

    同一账号（同持有人）并发两笔出库打同一堆坨；在 ``_ship_code`` 处设
    栅栏同步，强制两线程都先读到余盐再先后落笔，把事故窗口确定性撑开。
    木尺 = sb_salt_mound.remain_ton；吊秤 = 入库吨 − Σ发运吨。
    """
    c, store = client
    login_writer(c)
    mound_id = 1  # 种子 MOUND-DEMO01：入库 42.5，已发 6.5，木尺余盐 36.0

    def wood_ruler() -> float:
        row = store.fetch_one("SELECT remain_ton FROM sb_salt_mound WHERE id=?", (mound_id,))
        return float(row["remain_ton"])

    def crane_scale() -> float:
        row = store.fetch_one(
            """
            SELECT m.stacked_ton - COALESCE((
                SELECT SUM(s.ship_ton) FROM sb_shipment s WHERE s.mound_id=m.id
            ), 0) AS remain
            FROM sb_salt_mound m WHERE m.id=?
            """,
            (mound_id,),
        )
        return float(row["remain"])

    def fire_double_dispatch(ship_ton: float = 3.0, consignee: str = "双影复现"):
        barrier = threading.Barrier(2, timeout=3)
        orig_code = ship_flow_module._ship_code

        def synced_code() -> str:
            try:
                barrier.wait(timeout=3)
            except threading.BrokenBarrierError:
                pass
            return orig_code()

        monkeypatch.setattr(ship_flow_module, "_ship_code", synced_code)
        results = [None, None]

        def worker(idx: int, http: TestClient) -> None:
            try:
                results[idx] = http.post(
                    "/api/ship/dispatch",
                    json={"mound_id": mound_id, "ship_ton": ship_ton, "consignee": consignee},
                )
            except Exception as exc:  # noqa: BLE001 - 争用下任何异常都要带回断言
                results[idx] = exc

        with TestClient(app_module.app) as c2:
            login_writer(c2)  # 同一账号第二个会话：同持有人并发
            t1 = threading.Thread(target=worker, args=(0, c))
            t2 = threading.Thread(target=worker, args=(1, c2))
            t1.start()
            t2.start()
            t1.join(timeout=20)
            t2.join(timeout=20)
        for r in results:
            if isinstance(r, Exception):
                raise r
            assert r is not None, "并发线程未归队"
        return results

    return SimpleNamespace(
        client=c,
        store=store,
        mound_id=mound_id,
        wood_ruler=wood_ruler,
        crane_scale=crane_scale,
        fire_double_dispatch=fire_double_dispatch,
    )