"""saltbrine-14 · 甲路径测：余盐出库与堆坨台账必须同一数据库事务双写。

分裂则事务失败且正式出库区零增；双影脏行须能指出是出库栏还是堆坨栏先写。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

import app as app_module
from conftest import HALF_JIN_TON, login_writer


def test_incident_repro_dual_shadow_dirty_rows(dual_shadow_outbound):
    """夹具「吊秤与木尺双影出库」复现事故：

    发运扣余服务与堆坨台账服务各写各的未同事务，两侧各落正式脏行。
    """
    fx = dual_shadow_outbound
    results = fx.fire_double_dispatch(ship_ton=3.0)
    statuses = sorted(r.status_code for r in results)
    assert all(s in (200, 409) for s in statuses) and 200 in statuses, f"不许 5xx: {statuses}"
    ok_count = sum(1 for r in results if r.status_code == 200)
    row = fx.store.fetch_one(
        "SELECT COUNT(*) AS c FROM sb_shipment WHERE mound_id=?",
        (fx.mound_id,),
    )
    # 正式出库区增量须等于成功笔数：分裂失败的那笔零增
    assert row["c"] == 1 + ok_count, "失败笔在出库栏落了正式脏行"
    # 双影不得分家：木尺（坨内余盐）== 吊秤（入库吨 − 出库累计）
    ruler, crane = fx.wood_ruler(), fx.crane_scale()
    assert abs(ruler - crane) <= HALF_JIN_TON, (
        f"双影分裂：木尺 {ruler} 吨 vs 吊秤 {crane} 吨，差 {round(ruler - crane, 6)} 吨"
    )


def test_split_failure_zero_formal_increment(client):
    """分裂则事务失败且正式出库区零增：发运单落笔失败，余盐不得独扣。"""
    c, store = client
    login_writer(c)
    store.execute(
        """
        CREATE TRIGGER sb_f14_fail_ship BEFORE INSERT ON sb_shipment
        BEGIN SELECT RAISE(ABORT, 'sb_f14_forced_split'); END
        """
    )
    probe = TestClient(app_module.app, raise_server_exceptions=False)
    probe.headers.update(c.headers)
    before = store.fetch_one("SELECT remain_ton FROM sb_salt_mound WHERE id=1")
    r = probe.post("/api/ship/dispatch", json={"mound_id": 1, "ship_ton": 2.0, "consignee": "分裂探针"})
    assert r.status_code >= 400
    after = store.fetch_one("SELECT remain_ton FROM sb_salt_mound WHERE id=1")
    assert after["remain_ton"] == before["remain_ton"], "堆坨栏独落脏行"
    cnt = store.fetch_one("SELECT COUNT(*) AS c FROM sb_shipment WHERE mound_id=1")
    assert cnt["c"] == 1, "出库栏独落脏行"


def test_dual_shadow_report_names_first_writer(client):
    """双影脏行须能指出是出库栏还是堆坨栏先写。"""
    _c, store = client
    from backend.mound_flow import SaltMoundFlow

    flow = SaltMoundFlow(store)
    # 出库栏先写：发运单多落 2 吨，堆坨栏未扣
    store.execute(
        """
        INSERT INTO sb_shipment(ship_code, mound_id, grade_cert_id, ship_ton, consignee,
            shipped_at, dispatcher)
        VALUES ('SHIP-DIRTY-OUT', 1, 1, 2.0, '脏行探针', '2025-12-02T09:00:00Z', '测试')
        """
    )
    rep = flow.dual_shadow_report(1)
    assert rep["dirty"] is True
    assert rep["first_writer"] == "ship", "出库栏先写须能指出"
    # 堆坨栏先写：木尺多扣 2.5 吨，净差转正（扣减 > 出库累计）
    store.execute("UPDATE sb_salt_mound SET remain_ton = remain_ton - 2.5 WHERE id=1")
    rep2 = flow.dual_shadow_report(1)
    assert rep2["dirty"] is True
    assert rep2["first_writer"] == "mound", "堆坨栏先写须能指出"


def test_qualified_lamp_audit_only_checks_never_changes(client):
    """结晶分级服务本枪不改证态，只核双影是否误抬合格灯。"""
    _c, store = client
    from backend.crystal_flow import CrystalGradeFlow

    flow = CrystalGradeFlow(store)
    clean = flow.dual_shadow_lamp_audit()
    assert all(not r["lamp_misraised"] for r in clean)
    # 手刻双影脏行：木尺与吊秤差 1.25 吨（超半斤）
    store.execute("UPDATE sb_salt_mound SET remain_ton = remain_ton - 1.25 WHERE id=1")
    flagged = {r["cert_code"]: r for r in flow.dual_shadow_lamp_audit()}
    assert flagged["CERT-DEMO01"]["lamp_misraised"] is True, "双影误抬合格灯须被核出"
    cert = store.fetch_one(
        "SELECT qualified, voided FROM sb_crystal_grade WHERE cert_code='CERT-DEMO01'"
    )
    assert cert["qualified"] == 1 and cert["voided"] == 0, "核查不得改证态"


def test_scale_halt_and_second_zeroing_enter_chronicle(client):
    """差超半斤须停秤报修；刮净秤砣后二次校零记录入编年；缺同源刻度禁出库。"""
    c, store = client
    login_writer(c)
    store.execute("UPDATE sb_salt_mound SET remain_ton = remain_ton - 1.25 WHERE id=1")
    r = c.post("/api/ship/dispatch", json={"mound_id": 1, "ship_ton": 1.0, "consignee": "抢运"})
    assert r.status_code == 409, "缺同源刻度须禁出库"
    assert r.json()["detail"]["code"] == "SCALE_DRIFT"
    mound = store.fetch_one("SELECT scale_state FROM sb_salt_mound WHERE id=1")
    assert mound["scale_state"] == "halted", "木尺与廊柱刻度差超半斤须停秤"
    actions = [a["action"] for a in store.fetch_all("SELECT action FROM sb_audit_trail")]
    assert "scale_halt_repair" in actions, "停秤报修须入编年"
    # 刮净秤砣 + 二次校零
    r2 = c.post("/api/mound/1/calibrate")
    assert r2.status_code == 200
    rep = r2.json()["item"]
    assert rep["dirty"] is False
    assert rep["scale_state"] == "calibrated"
    expect = round(42.5 - 6.5, 4)
    got = store.fetch_one("SELECT remain_ton FROM sb_salt_mound WHERE id=1")["remain_ton"]
    assert abs(got - expect) <= HALF_JIN_TON, "刮净后木尺须回到吊秤实绩"
    actions2 = [a["action"] for a in store.fetch_all("SELECT action FROM sb_audit_trail")]
    assert "scale_zero_first" in actions2, "首次校零须入编年"
    assert "scale_zero_second" in actions2, "二次校零须入编年"
    # 校准复秤后放行
    r3 = c.post("/api/ship/dispatch", json={"mound_id": 1, "ship_ton": 1.0, "consignee": "复运"})
    assert r3.status_code == 200
