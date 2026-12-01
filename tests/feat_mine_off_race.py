"""停矿开批闸案·争用红测（oreassay-15）。

争用失败测验矿政双抢「停矿开批互斥」无锁双成。
并发争用占位键：停矿开批互斥。开批争用败者不得落正式批，痕可稽。
并发双请求点名：duel_mine_off_lot。
"""
from __future__ import annotations

import os
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

dbmod.DB_PATH = ROOT / "data" / "test_mine_off_race.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

from app import app  # noqa: E402

MUTEX_KEY = "停矿开批互斥"
DUEL_TAG = "duel_mine_off_lot"
OFF_MINE_ID = 1


@pytest.fixture(scope="module")
def client():
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def auth(client, user="admin", password="admin123"):
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _raw_conn():
    conn = sqlite3.connect(dbmod.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _formal_count() -> int:
    with _raw_conn() as conn:
        return conn.execute("SELECT COUNT(*) c FROM ore_lots").fetchone()["c"]


def test_duel_mine_off_lot_both_requests_blocked(client):
    """点名 duel_mine_off_lot：停矿山并发双抢，两笔均不得落正式批。"""
    h = auth(client)
    assert client.post(f"/api/mines/{OFF_MINE_ID}/decommission", headers=h).status_code == 200

    barrier = threading.Barrier(2)
    results: list = []
    before = _formal_count()

    def duel(seq: int, username: str, password: str):
        local = auth(client, username, password)
        barrier.wait()
        r = client.post(
            "/api/lots",
            headers=local,
            json={
                "code": f"{DUEL_TAG}-off-{seq}-{os.urandom(3).hex()}",
                "mine_id": OFF_MINE_ID,
                "ore_kind": "铜精矿",
                "gross_tonnes": 300 + seq,
            },
        )
        results.append(r.status_code)

    t1 = threading.Thread(target=duel, args=(1, "admin", "admin123"))
    t2 = threading.Thread(target=duel, args=(2, "assayer", "assay123"))
    t1.start(); t2.start()
    t1.join(30); t2.join(30)
    assert sorted(results) == [409, 409]
    # 正式册零增：败者（实为双败）不得落正式批
    assert _formal_count() == before

    # 痕可稽：停矿拒写审计留痕且带案签键名
    logs = client.get("/api/audit/mine-off", headers=h).json()
    deny = [x for x in logs if x["action"] == "lot.deny_mine_off"]
    assert len(deny) >= 2
    assert all("oreassay-15" in x["detail"] for x in deny)


def test_mutex_serializes_duel_on_active_mine(client):
    """同一互斥键下在役矿双抢：至多一笔成正式批，败者 409 且零正式改。"""
    h = auth(client)
    barrier = threading.Barrier(2)
    outcomes: list = []
    before = _formal_count()

    def open_duel(seq: int, username: str, password: str):
        local = auth(client, username, password)
        barrier.wait()
        r = client.post(
            "/api/lots",
            headers=local,
            json={
                "code": f"{DUEL_TAG}-act-{seq}-{os.urandom(3).hex()}",
                "mine_id": 2,
                "ore_kind": "铁精矿",
                "gross_tonnes": 600 + seq,
            },
        )
        outcomes.append((r.status_code, r.json() if r.status_code == 200 else None))

    t1 = threading.Thread(target=open_duel, args=(1, "admin", "admin123"))
    t2 = threading.Thread(target=open_duel, args=(2, "assayer", "assay123"))
    t1.start(); t2.start()
    t1.join(30); t2.join(30)

    statuses = sorted(s for s, _ in outcomes)
    assert statuses[0] == 200
    assert statuses[1] == 409
    # 正式册增量严格等于成功笔数，无锁双成被消灭
    assert _formal_count() == before + 1

    # 争用占位键痕可稽：锁事件里出现「停矿开批互斥」且已成对释放
    with _raw_conn() as conn:
        keys = [
            r["resource_key"]
            for r in conn.execute(
                "SELECT DISTINCT resource_key FROM lock_events WHERE resource_key=?",
                (MUTEX_KEY,),
            ).fetchall()
        ]
        assert keys == [MUTEX_KEY]
        acquires = conn.execute(
            "SELECT COUNT(*) c FROM lock_events WHERE resource_key=? AND action='acquire'",
            (MUTEX_KEY,),
        ).fetchone()["c"]
        releases = conn.execute(
            "SELECT COUNT(*) c FROM lock_events WHERE resource_key=? AND action='release'",
            (MUTEX_KEY,),
        ).fetchone()["c"]
        assert acquires >= 1 and releases == acquires

    # 败者留痕
    logs = client.get("/api/audit/mine-off", headers=h).json()
    contented = [x for x in logs if x["action"] == "lot.open_contention_lose"]
    assert contented, "争用败者须有审计痕迹"
    assert MUTEX_KEY in contented[0]["detail"]
