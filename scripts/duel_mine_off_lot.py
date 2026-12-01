#!/usr/bin/env python3
"""停矿开批闸案并发压测 — 点名 duel_mine_off_lot。

独立脚本（不经 pytest），对运行中的服务打真实并发 HTTP 双请求：
  枪1 停矿山双抢：两笔正式开批皆须 409，正式册零增；
  枪2 在役矿双抢：恰一成一败，败者 409，正式册严格 +1；
  校验锁事件占位键「停矿开批互斥」成对 acquire/release，痕可稽。

用法：python scripts/duel_mine_off_lot.py [base_url]
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.request
import urllib.error

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8015"
MUTEX_KEY = "停矿开批互斥"
CASE = "oreassay-15"


def _req(method: str, path: str, token: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode())
        except Exception:
            payload = {}
        return exc.code, payload


def login(user: str, pw: str) -> str:
    _, body = _req("POST", "/api/auth/login", body={"username": user, "password": pw})
    return body["token"]


def count_formal(token: str) -> int:
    _, lots = _req("GET", "/api/lots", token)
    return len(lots)


def duel(mine_id: int, seq: int, token: str, sink: list, barrier: threading.Barrier) -> None:
    code = f"duel_mine_off_lot-{mine_id}-{seq}-{os.urandom(3).hex()}"
    barrier.wait()
    status, body = _req(
        "POST", "/api/lots", token,
        {"code": code, "mine_id": mine_id, "ore_kind": "铜精矿", "gross_tonnes": 321 + seq},
    )
    sink.append((status, code, body))


def run_duel(mine_id: int, expect: str) -> tuple:
    t1 = login("admin", "admin123")
    t2 = login("assayer", "assay123")
    before = count_formal(t1)
    barrier = threading.Barrier(2)
    sink: list = []
    threads = [
        threading.Thread(target=duel, args=(mine_id, 1, t1, sink, barrier)),
        threading.Thread(target=duel, args=(mine_id, 2, t2, sink, barrier)),
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join(30)
    after = count_formal(t1)
    statuses = sorted(s[0] for s in sink)
    return statuses, before, after, sink


def main() -> int:
    admin = login("admin", "admin123")
    print(f"[duel_mine_off_lot] target={BASE} case={CASE}")

    # 枪1：停矿山（MINE-TC-01=1）双抢，双败 409，正式册零增
    _req("POST", "/api/mines/1/decommission", admin)
    statuses, before, after, sink = run_duel(1, "offline")
    print(f"枪1 停矿山双抢 statuses={statuses} formal {before}->{after}")
    for st, code, body in sink:
        print(f"   - {code}: {st} {body.get('detail', '')[:60]}")
    assert statuses == [409, 409], "停矿山双抢必须双 409"
    assert after == before, "停矿山正式册必须零增"

    # 枪2：在役矿（MINE-FE-02=2）双抢，一成一败，正式册严格 +1
    statuses, before, after, sink = run_duel(2, "active")
    print(f"枪2 在役矿双抢 statuses={statuses} formal {before}->{after}")
    for st, code, body in sink:
        print(f"   - {code}: {st} {body.get('detail', '')[:60]}")
    assert statuses == [200, 409], "在役矿双抢必须恰一成一败"
    assert after == before + 1, "在役矿正式册增量须严格等于成功笔数"

    # 锁痕：占位键存在且 acquire/release 成对
    _, locks = _req("GET", "/api/locks", admin)
    mine_off_locks = [e for e in locks if e["resource_key"] == MUTEX_KEY]
    acquires = [e for e in mine_off_locks if e["action"] == "acquire"]
    releases = [e for e in mine_off_locks if e["action"] == "release"]
    print(f"锁痕 占位键=「{MUTEX_KEY}」 acquire={len(acquires)} release={len(releases)}")
    assert acquires and len(acquires) == len(releases), "锁事件须成对释放，痕可稽"

    # 审计专卷可稽
    _, audit_rows = _req("GET", "/api/audit/mine-off", admin)
    denies = [r for r in audit_rows if r["action"] == "lot.deny_mine_off"]
    loses = [r for r in audit_rows if r["action"] == "lot.open_contention_lose"]
    print(f"审计专卷 停矿拒开={len(denies)} 争用败者={len(loses)} 总卷={len(audit_rows)}")
    assert denies and loses, "拒开与争用败者均须留痕"

    print("[duel_mine_off_lot] PASS：败方零正式改，正式册零越界，痕可稽")
    return 0


if __name__ == "__main__":
    sys.exit(main())
