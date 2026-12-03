#!/usr/bin/env python3
"""saltbrine-14「吊秤与木尺双影出库」并发双请求复现脚本。

同一账号并发两笔出库打同一堆坨，比对吊秤（入库吨 − Σ发运吨）与
木尺（remain_ton）：

- 双影一致 → 退出码 0（余盐双写闸有效）
- 双影分裂 → 退出码 1（事故复现）

用法::

    python3 race_sb_f14_dual_shadow.py --selftest
    python3 race_sb_f14_dual_shadow.py --base-url http://127.0.0.1:13140 --mound-id 1 --ship-ton 3
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading

HALF_JIN_TON = 0.00025  # 半斤 = 0.25 kg = 0.00025 吨


def _fire_pair(post, url, payload):
    """并发双请求：栅栏同步起跑。"""
    barrier = threading.Barrier(2, timeout=10)
    results = [None, None]

    def worker(i):
        try:
            barrier.wait(timeout=10)
        except threading.BrokenBarrierError:
            pass
        try:
            results[i] = post(url, payload)
        except Exception as exc:  # noqa: BLE001
            results[i] = exc

    threads = [threading.Thread(target=worker, args=(i,)) for i in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return results


def _report(mound, shipped_sum) -> int:
    crane = round(mound["stacked_ton"] - shipped_sum, 4)
    ruler = mound["remain_ton"]
    drift = round(ruler - crane, 6)
    split = abs(drift) > HALF_JIN_TON
    print(
        json.dumps(
            {
                "mound_id": mound["id"],
                "mound_code": mound.get("mound_code"),
                "木尺_remain_ton": ruler,
                "吊秤_stacked_minus_shipped": crane,
                "双影差_ton": drift,
                "半斤容差_ton": HALF_JIN_TON,
                "verdict": "SPLIT-事故复现" if split else "CONSISTENT-双影一致",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 1 if split else 0


def selftest(args) -> int:
    """进程内起 TestClient 复现；在 _ship_code 处设栅栏确定性撑开事故窗口。"""
    tmp = tempfile.mkdtemp(prefix="sb_f14_race_")
    os.environ["SALTBRINE_DB"] = os.path.join(tmp, "race.db")
    from fastapi.testclient import TestClient

    import app as app_module
    import backend.ship_flow as ship_flow_module
    from backend.store import SaltbrineStore, set_store

    store = SaltbrineStore(os.environ["SALTBRINE_DB"])
    store.load_seed_file(app_module.FIXTURES)
    set_store(store)

    barrier = threading.Barrier(2, timeout=10)
    orig_code = ship_flow_module._ship_code

    def synced_code():
        try:
            barrier.wait(timeout=10)
        except threading.BrokenBarrierError:
            pass
        return orig_code()

    ship_flow_module._ship_code = synced_code

    with TestClient(app_module.app) as c:
        tok = c.post("/api/auth/login", json={"username": args.user, "password": args.password})
        tok.raise_for_status()
        c.headers.update({"X-Saltbrine-Token": tok.json()["token"]})
        results = _fire_pair(
            lambda url, payload: c.post(url, json=payload),
            "/api/ship/dispatch",
            {"mound_id": args.mound_id, "ship_ton": args.ship_ton, "consignee": "race-双影"},
        )
        for r in results:
            print("dispatch →", getattr(r, "status_code", repr(r)))
        mound = store.fetch_one("SELECT * FROM sb_salt_mound WHERE id=?", (args.mound_id,))
        shipped = store.fetch_one(
            "SELECT COALESCE(SUM(ship_ton),0) AS s FROM sb_shipment WHERE mound_id=?",
            (args.mound_id,),
        )["s"]
        return _report(mound, shipped)


def remote(args) -> int:
    import httpx

    with httpx.Client(base_url=args.base_url, timeout=15.0) as c:
        tok = c.post("/api/auth/login", json={"username": args.user, "password": args.password})
        tok.raise_for_status()
        headers = {"X-Saltbrine-Token": tok.json()["token"]}
        results = _fire_pair(
            lambda url, payload: c.post(url, json=payload, headers=headers),
            "/api/ship/dispatch",
            {"mound_id": args.mound_id, "ship_ton": args.ship_ton, "consignee": "race-双影"},
        )
        for r in results:
            print("dispatch →", getattr(r, "status_code", repr(r)))
        mounds = c.get("/api/mound/list", headers=headers).json()["items"]
        ships = c.get("/api/ship/list", headers=headers).json()["items"]
        mound = [m for m in mounds if m["id"] == args.mound_id][0]
        shipped = sum(s["ship_ton"] for s in ships if s["mound_id"] == args.mound_id)
        return _report(mound, shipped)


def main() -> None:
    ap = argparse.ArgumentParser(description="saltbrine-14 双影争用复现")
    ap.add_argument("--selftest", action="store_true", help="进程内起 TestClient，无需起服务")
    ap.add_argument("--base-url", default="http://127.0.0.1:13140")
    ap.add_argument("--mound-id", type=int, default=1)
    ap.add_argument("--ship-ton", type=float, default=3.0)
    ap.add_argument("--user", default="salter")
    ap.add_argument("--password", default="brine-demo")
    args = ap.parse_args()
    code = selftest(args) if args.selftest else remote(args)
    sys.exit(code)


if __name__ == "__main__":
    main()
