"""pytest 夹具。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.humidity_stub import get_humidity_stub
from backend.identity import IdentityService
from backend.refract_stub import get_refract_stub
from backend.store import SaltbrineStore, set_store
import app as app_module

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "fixtures" / "seed.json"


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