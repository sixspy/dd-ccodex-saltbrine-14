"""saltbrine-14 · 乙测：发运扣余页余盐与堆坨台账同窗同源，不得假绿。

廊柱刻度漆须与堆坨木尺同源；双影以木尺为准，不得信廊柱单读。
"""
from __future__ import annotations

from pathlib import Path

from conftest import HALF_JIN_TON, login_writer

ROOT = Path(__file__).resolve().parent.parent


def test_five_pages_served(client):
    """五页须可达：发运扣余页、堆坨台账页、结晶分级页、卤度封存页、盐田首页。"""
    c, _store = client
    for path in ("/index", "/mounds", "/ship", "/crystal", "/seal"):
        r = c.get(path)
        assert r.status_code == 200, path


def test_ship_list_remain_same_source_as_wood_ruler(client):
    """出库页余盐须与堆坨木尺同源：发运单所附余盐 == 台账木尺读数。"""
    c, _store = client
    login_writer(c)
    r = c.post("/api/ship/dispatch", json={"mound_id": 1, "ship_ton": 2.0, "consignee": "同源校验"})
    assert r.status_code == 200
    ships = c.get("/api/ship/list").json()["items"]
    mounds = {m["id"]: m for m in c.get("/api/mound/list").json()["items"]}
    latest = {}
    for it in ships:
        cur = latest.get(it["mound_id"])
        if cur is None or (it["shipped_at"], it["id"]) > (cur["shipped_at"], cur["id"]):
            latest[it["mound_id"]] = it
    item = latest[1]
    assert "remain_after" in item, "出库页余盐缺同源刻度"
    assert abs(item["remain_after"] - mounds[1]["remain_ton"]) <= HALF_JIN_TON, "同窗不同源"
    assert abs(item["remain_after"] - 34.0) <= HALF_JIN_TON


def test_ship_page_wires_wood_ruler_column():
    """发运扣余页须挂木尺同源余盐栏与双影告警，不得信廊柱单读。"""
    ship_html = (ROOT / "frontend" / "ship.html").read_text(encoding="utf-8")
    app_js = (ROOT / "frontend" / "assets" / "app.js").read_text(encoding="utf-8")
    assert "余盐" in ship_html, "发运扣余页缺余盐栏"
    assert "remain_after" in app_js, "出库页余盐未绑同源刻度"
    assert "dual_shadow_ok" in app_js, "双影告警未接线"


def test_drifted_mound_not_false_green(client):
    """木尺与廊柱刻度差超半斤：同窗须亮停秤告警，不得假绿；余盐以木尺为准。"""
    c, store = client
    login_writer(c)
    store.execute("UPDATE sb_salt_mound SET remain_ton = remain_ton - 1.25 WHERE id=1")
    ships = [i for i in c.get("/api/ship/list").json()["items"] if i["mound_id"] == 1]
    assert ships, "种子发运单丢失"
    assert all(i["dual_shadow_ok"] is False for i in ships), "出库栏不得假绿"
    mound = [m for m in c.get("/api/mound/list").json()["items"] if m["id"] == 1][0]
    assert mound["dual_shadow_ok"] is False, "堆坨台账不得假绿"
    # 双影以木尺为准：历史发运单所附余盐仍是落笔时木尺读数，不得被廊柱单读改写
    latest = max(ships, key=lambda i: (i["shipped_at"], i["id"]))
    assert abs(latest["remain_after"] - 36.0) <= HALF_JIN_TON
