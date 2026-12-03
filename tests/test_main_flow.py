"""主链路 pytest：纳潮 → 蒸发 → 封存 → 分级 → 堆坨 → 发运。"""
from __future__ import annotations

from backend.refract_stub import get_refract_stub
from conftest import login_writer


def test_meta_and_health(client):
    c, _store = client
    h = c.get("/api/health")
    assert h.status_code == 200
    m = c.get("/api/meta")
    assert m.status_code == 200
    body = m.json()
    assert "盐田" in body["name"]
    assert body["schema_counts"]["shipments"] >= 1


def test_login_and_viewer_readonly(client):
    c, _store = client
    bad = c.post("/api/auth/login", json={"username": "salter", "password": "wrong"})
    assert bad.status_code == 401
    login_writer(c)
    tide = c.get("/api/tide/ledgers")
    assert tide.status_code == 200
    assert len(tide.json()["items"]) >= 2
    c.headers.clear()
    vr = c.post("/api/auth/login", json={"username": "viewer", "password": "brine-demo"})
    token = vr.json()["token"]
    c.headers.update({"X-Saltbrine-Token": token})
    blocked = c.post(
        "/api/tide/ledgers",
        json={
            "pond_code": "NC-X9",
            "tide_date": "2025-12-02",
            "inflow_cubic": 100,
            "salinity_start": 1.0,
            "salinity_end": 1.5,
        },
    )
    assert blocked.status_code == 403


def test_policy_no_grade_without_seal(client):
    c, store = client
    login_writer(c)
    evap_id = store.execute(
        """
        INSERT INTO sb_evap_reading(
            pool_code, sampled_at, brix_value, surface_temp_c,
            refract_source, operator_name, humidity_source
        ) VALUES ('ZF-T1','2025-12-02T00:00:00Z',20.0,30.0,'manual','测试', 'manual')
        """
    )
    resp = c.post(
        "/api/crystal/issue",
        json={
            "brine_seal_id": 999,
            "grade_class": "一级",
            "net_ton": 10,
            "moisture_pct": 0.2,
        },
    )
    assert resp.status_code == 409
    void_seal = store.execute(
        """
        INSERT INTO sb_brine_seal(seal_code, evap_reading_id, sealed_at, sealed_brix, witness, status)
        VALUES ('SEAL-VOID', ?, '2025-12-02T01:00:00Z', 20.0, '人', 'void')
        """,
        (evap_id,),
    )
    resp2 = c.post(
        "/api/crystal/issue",
        json={
            "brine_seal_id": void_seal,
            "grade_class": "一级",
            "net_ton": 10,
            "moisture_pct": 0.2,
        },
    )
    assert resp2.status_code == 409


def test_full_chain_extension(client):
    c, store = client
    login_writer(c)
    tide = c.post(
        "/api/tide/ledgers",
        json={
            "pond_code": "NC-B9",
            "tide_date": "2025-12-02",
            "inflow_cubic": 500,
            "salinity_start": 2.2,
            "salinity_end": 3.0,
        },
    )
    assert tide.status_code == 200
    tide_id = tide.json()["item"]["id"]
    evap = c.post(
        "/api/evap/readings/manual",
        json={
            "pool_code": "NC-B9-EV",
            "brix_value": 19.5,
            "surface_temp_c": 32,
            "tide_ledger_id": tide_id,
        },
    )
    evap_id = evap.json()["item"]["id"]
    seal = c.post("/api/seal/create", json={"evap_reading_id": evap_id})
    assert seal.status_code == 200
    seal_id = seal.json()["item"]["id"]
    grade = c.post(
        "/api/crystal/issue",
        json={
            "brine_seal_id": seal_id,
            "grade_class": "优级",
            "net_ton": 15,
            "moisture_pct": 0.18,
        },
    )
    assert grade.status_code == 200
    cert_id = grade.json()["item"]["id"]
    mound = c.post(
        "/api/mound/stack",
        json={"grade_cert_id": cert_id, "yard_slot": "YK-北垛-01", "stacked_ton": 15},
    )
    assert mound.status_code == 200
    mound_id = mound.json()["item"]["id"]
    ship = c.post(
        "/api/ship/dispatch",
        json={"mound_id": mound_id, "ship_ton": 3.5, "consignee": "测试港务"},
    )
    assert ship.status_code == 200
    remain = store.fetch_one("SELECT remain_ton FROM sb_salt_mound WHERE id=?", (mound_id,))
    assert abs(remain["remain_ton"] - 11.5) < 0.01


def test_ship_blocked_without_qualified_cert(client):
    c, store = client
    login_writer(c)
    evap_id = store.execute(
        """
        INSERT INTO sb_evap_reading(pool_code, sampled_at, brix_value, surface_temp_c,
            refract_source, operator_name, humidity_source)
        VALUES ('ZF-Q1','2025-12-02T02:00:00Z',19.0,28.0,'manual','测试','manual')
        """
    )
    seal_id = store.execute(
        """
        INSERT INTO sb_brine_seal(seal_code, evap_reading_id, sealed_at, sealed_brix, witness, status)
        VALUES ('SEAL-Q1', ?, '2025-12-02T03:00:00Z', 19.0, '人', 'sealed')
        """,
        (evap_id,),
    )
    cert_id = store.execute(
        """
        INSERT INTO sb_crystal_grade(cert_code, brine_seal_id, grade_class, net_ton, moisture_pct,
            issued_at, issuer, qualified, voided)
        VALUES ('CERT-BAD', ?, '工业盐', 5, 0.9, '2025-12-02T04:00:00Z', '测试', 0, 0)
        """,
        (seal_id,),
    )
    mound_id = store.execute(
        """
        INSERT INTO sb_salt_mound(mound_code, yard_slot, grade_cert_id, stacked_ton, remain_ton,
            stacked_at, stacker)
        VALUES ('M-BAD', 'YK-1', ?, 5, 5, '2025-12-02T05:00:00Z', '测试')
        """,
        (cert_id,),
    )
    ship = c.post(
        "/api/ship/dispatch",
        json={"mound_id": mound_id, "ship_ton": 1, "consignee": "X"},
    )
    assert ship.status_code == 409


def test_refract_stub_no_cache_when_disconnected(client):
    c, _store = client
    login_writer(c)
    stub = get_refract_stub()
    stub._last_live_brix = 25.0
    live = c.get("/api/stubs/refract/read?allow_cache=true")
    assert live.json()["ok"] is False
    c.post("/api/stubs/refract/connect", json={"cable_id": "CBL-TEST"})
    ok = c.get("/api/stubs/refract/read")
    assert ok.json()["ok"] is True
    evap = c.post(
        "/api/evap/readings/live",
        json={"pool_code": "ZF-L1", "surface_temp_c": 30},
    )
    assert evap.status_code == 200
    assert evap.json()["item"]["refract_source"] == "refract_live"