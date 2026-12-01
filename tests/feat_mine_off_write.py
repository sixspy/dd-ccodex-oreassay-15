"""停矿开批闸案·甲路径红测（oreassay-15）。

复现点名：MINE-TC-01 inactive 仍 open lot。
口径（甲路径，不与乙路径混用）：停矿山新开批整笔拒写，
矿批正式册 ore_lots 禁止增号；鉴权登录与本地库均冻结。
本文件只盯正式册零增，不涉及影子草案（乙路径见 feat_mine_off_mirage.py）。
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

dbmod.DB_PATH = ROOT / "data" / "test_mine_off_write.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

from app import app  # noqa: E402

OFF_MINE_CODE = "MINE-TC-01"
OFF_MINE_ID = 1
CASE_TAG = "oreassay-15"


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


def _mine_status() -> str:
    with _raw_conn() as conn:
        return conn.execute(
            "SELECT status FROM mines WHERE code=?", (OFF_MINE_CODE,)
        ).fetchone()["status"]


def test_rollcall_mine_tc01_inactive_still_open_lot(client):
    """点名复现：MINE-TC-01 停用（inactive）后仍尝试 open lot，必须整笔拒写。"""
    h = auth(client)
    # 当班停役令：MINE-TC-01 active → inactive
    r = client.post(f"/api/mines/{OFF_MINE_ID}/decommission", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "inactive"
    assert _mine_status() == "inactive"

    before = _formal_count()
    r = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": f"LOT-OFF-WRITE-{int(time.time())}",
            "mine_id": OFF_MINE_ID,
            "ore_kind": "铜精矿",
            "gross_tonnes": 999,
        },
    )
    # 甲路径：整笔拒写
    assert r.status_code == 409, r.text
    # 矿批正式册禁止增号
    assert _formal_count() == before


def test_deny_writes_mine_code_and_decommission_date(client):
    """拒开须写矿山码与停役日：审计痕可稽，且 detail 同时带矿山码与停役日。"""
    h = auth(client)
    with _raw_conn() as conn:
        row = conn.execute(
            "SELECT inactive_at FROM mines WHERE code=?", (OFF_MINE_CODE,)
        ).fetchone()
        inactive_at = row["inactive_at"]
    assert inactive_at

    code = f"LOT-OFF-AUD-{int(time.time())}"
    r = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": code,
            "mine_id": OFF_MINE_ID,
            "ore_kind": "铜精矿",
            "gross_tonnes": 888,
        },
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert OFF_MINE_CODE in detail
    assert str(int(inactive_at)) in detail

    logs = client.get("/api/audit/mine-off", headers=h).json()
    hits = [x for x in logs if x.get("target") == OFF_MINE_CODE and x["action"] == "lot.deny_mine_off"]
    assert hits, "拒开审计须可按停矿专卷稽出矿山码"
    assert CASE_TAG in hits[0]["detail"]
    assert str(int(inactive_at)) in hits[0]["detail"]


def test_local_db_frozen_by_trigger(client):
    """本地库冻结：绕过鉴权直插 ore_lots，SQLite 触发器须拦停，正式册零增。"""
    before = _formal_count()
    with pytest.raises(sqlite3.IntegrityError):
        with _raw_conn() as conn:
            conn.execute(
                "INSERT INTO ore_lots(code,mine_id,ore_kind,gross_tonnes,status,sampled_at,note) "
                "VALUES(?,?,?,?,?,?,?)",
                ("LOT-BYPASS-SQL", OFF_MINE_ID, "铜精矿", 1, "open", time.time(), "绕接口直插"),
            )
    assert _formal_count() == before


def test_sampled_intent_also_blocked_for_offline_mine(client):
    """矿山态与矿批跨表联检：停矿山新批连取样意图都不得落，封样服务须跨表拒绝。"""
    h = auth(client)
    r = client.post(
        "/api/samples",
        headers=h,
        json={
            "code": f"SMP-OFF-{int(time.time())}",
            "lot_id": 2,  # lot 2 隶属 MINE-TC-01（已停用）
            "weight_kg": 1.5,
        },
    )
    assert r.status_code == 409, r.text
    assert OFF_MINE_CODE in r.json()["detail"]
    with _raw_conn() as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM sample_seals WHERE code LIKE 'SMP-OFF-%'"
        ).fetchone()["c"] == 0


def test_active_mine_lot_path_unaffected(client):
    """闸只落在停矿山：在役矿山开批不受影响，避免过度冻结。"""
    h = auth(client)
    before = _formal_count()
    r = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": f"LOT-ACTIVE-{int(time.time())}",
            "mine_id": 2,
            "ore_kind": "铁精矿",
            "gross_tonnes": 777,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"
    assert _formal_count() == before + 1
