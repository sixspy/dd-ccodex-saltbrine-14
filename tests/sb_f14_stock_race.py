"""saltbrine-14 · 争用测：余盐双写闸之下，同事务分裂仍过须红。"""
from __future__ import annotations

from conftest import HALF_JIN_TON, login_writer


def test_gate_blocks_same_holder_different_token(client):
    """余盐双写闸：同账号不同令牌的并发同样互斥，错令牌不得放闸。"""
    _c, store = client
    from backend.mutex import DUAL_WRITE_GATE_NAME, ResourceMutex, dual_write_gate_key

    assert DUAL_WRITE_GATE_NAME == "余盐双写闸"
    mux = ResourceMutex(store)
    key = dual_write_gate_key(1)
    assert key.startswith("余盐双写闸")
    assert mux.acquire_exclusive(key, "salter", "tok-1", ttl_seconds=30) is True
    assert mux.acquire_exclusive(key, "salter", "tok-2", ttl_seconds=30) is False, "同持有人并发不得过闸"
    assert mux.release_exclusive(key, "salter", "tok-2") is False, "错令牌不得放闸"
    assert mux.release_exclusive(key, "salter", "tok-1") is True
    assert mux.acquire_exclusive(key, "salter", "tok-2", ttl_seconds=30) is True
    assert mux.release_exclusive(key, "salter", "tok-2") is True


def test_dispatch_blocked_while_gate_held(client):
    """闸被占时出库不得过：同事务分裂仍过须红。"""
    c, store = client
    login_writer(c)
    from backend.mutex import ResourceMutex, dual_write_gate_key

    mux = ResourceMutex(store)
    key = dual_write_gate_key(1)
    assert mux.acquire_exclusive(key, "salter", "held", ttl_seconds=60) is True
    try:
        r = c.post("/api/ship/dispatch", json={"mound_id": 1, "ship_ton": 1.0, "consignee": "抢闸"})
        assert r.status_code == 409, "余盐双写闸被占，出库仍过即分裂"
        cnt = store.fetch_one("SELECT COUNT(*) AS c FROM sb_shipment WHERE mound_id=1")
        assert cnt["c"] == 1, "闸下分裂落了正式脏行"
    finally:
        assert mux.release_exclusive(key, "salter", "held") is True


def test_concurrent_double_dispatch_never_splits(dual_shadow_outbound):
    """并发双请求过闸：要么序列化各扣各的，要么一过一挡；双影永不分家。"""
    fx = dual_shadow_outbound
    results = fx.fire_double_dispatch(ship_ton=3.0)
    statuses = [r.status_code for r in results]
    assert all(s in (200, 409) for s in statuses) and 200 in statuses, f"不许 5xx: {statuses}"
    ok_count = sum(1 for s in statuses if s == 200)
    row = fx.store.fetch_one(
        "SELECT COUNT(*) AS c FROM sb_shipment WHERE mound_id=?",
        (fx.mound_id,),
    )
    assert row["c"] == 1 + ok_count, "失败笔不得落正式出库行"
    ruler, crane = fx.wood_ruler(), fx.crane_scale()
    assert abs(ruler - crane) <= HALF_JIN_TON, (
        f"闸下双影分裂：木尺 {ruler} 吨 vs 吊秤 {crane} 吨"
    )
