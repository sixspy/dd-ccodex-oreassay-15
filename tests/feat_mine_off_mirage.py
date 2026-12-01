"""停矿开批闸案·乙路径红测（oreassay-15）。

复现点名：MINE-TC-01 inactive 仍 open lot。
口径（乙路径，不与甲路径混用）：开批意图只落影子批草案，
正式批区 ore_lots 零改，待复役后原子升正；禁影子批冒充正式；
总览不得把停矿新批当成可采齐套假绿（禁矿山页闪绿）。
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

dbmod.DB_PATH = ROOT / "data" / "test_mine_off_mirage.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

from app import app  # noqa: E402

OFF_MINE_CODE = "MINE-TC-01"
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


def _shadow_count() -> int:
    with _raw_conn() as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM lot_shadow_drafts WHERE mine_id=?",
            (OFF_MINE_ID,),
        ).fetchone()["c"]


def test_rollcall_inactive_lot_intent_becomes_shadow_only(client):
    """点名复现：停用矿山的开批意图只落影子草案，正式批区零改。"""
    h = auth(client)
    r = client.post(f"/api/mines/{OFF_MINE_ID}/decommission", headers=h)
    assert r.status_code == 200, r.text

    formal_before = _formal_count()
    shadow_before = _shadow_count()
    code = f"LOT-MIRAGE-{int(time.time())}"
    r = client.post(
        "/api/lots/shadow-draft",
        headers=h,
        json={
            "code": code,
            "mine_id": OFF_MINE_ID,
            "ore_kind": "铜精矿",
            "gross_tonnes": 424,
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "shadow_draft"
    assert body["mine_code"] == OFF_MINE_CODE
    # 正式批区零改
    assert _formal_count() == formal_before
    # 影子草案落账（跨表：草案带矿山码）
    assert _shadow_count() == shadow_before + 1

    listed = client.get("/api/lots", headers=h).json()
    assert all(x["code"] != code for x in listed), "影子批不得混入正式矿批册"


def test_shadow_draft_rejected_on_active_mine(client):
    """两边口径不混用：在役矿山不得落影子草案，乙路径只服务停矿山。"""
    h = auth(client)
    r = client.post(
        "/api/lots/shadow-draft",
        headers=h,
        json={
            "code": f"LOT-MIRAGE-BAD-{int(time.time())}",
            "mine_id": 2,
            "ore_kind": "铁精矿",
            "gross_tonnes": 100,
        },
    )
    assert r.status_code == 409, r.text


def test_dashboard_no_false_green_for_offline_mine_drafts(client):
    """失败测乙：总览把停矿新批当成可采齐套假绿——影子草案不得计入正式矿批。"""
    h = auth(client)
    d = client.get("/api/dashboard", headers=h).json()
    formal_total = client.get("/api/lots", headers=h)
    formal_codes = {x["code"] for x in formal_total.json()}
    assert all(not x.startswith("LOT-MIRAGE-") for x in formal_codes)
    # 总览须单列停役矿山数与待复役影子草案，且不并入 ore_lots
    assert d["inactive_mines"] >= 1
    assert d["lot_shadow_drafts_pending"] >= 1
    assert d["ore_lots"] == len(formal_codes)
    # 矿山台账不闪绿：inactive 不得被 row-ok 口径染绿（接口层状态如实暴露）
    mines = {m["code"]: m["status"] for m in client.get("/api/mines", headers=h).json()}
    assert mines[OFF_MINE_CODE] == "inactive"


def test_promotion_atomic_only_after_recommission(client):
    """复役后原子升正：复役前不得升正；复役后一次原子写正式册并清影子。"""
    h = auth(client)
    code = f"LOT-MIRAGE-PROMO-{int(time.time())}"
    r = client.post(
        "/api/lots/shadow-draft",
        headers=h,
        json={
            "code": code,
            "mine_id": OFF_MINE_ID,
            "ore_kind": "铜精矿",
            "gross_tonnes": 515,
        },
    )
    draft_id = r.json()["id"]
    formal_before = _formal_count()

    # 未复役升正须拒
    r = client.post(f"/api/lots/shadow-draft/{draft_id}/promote", headers=h)
    assert r.status_code == 409, r.text
    assert _formal_count() == formal_before

    # 矿政当班停役令撤回＝复役
    r = client.post(f"/api/mines/{OFF_MINE_ID}/recommission", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"

    # 原子升正：正式册 +1，影子草案清零，且新批为 open 正式批
    r = client.post(f"/api/lots/shadow-draft/{draft_id}/promote", headers=h)
    assert r.status_code == 200, r.text
    promoted = r.json()
    assert promoted["code"] == code
    assert promoted["status"] == "open"
    assert _formal_count() == formal_before + 1
    with _raw_conn() as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM lot_shadow_drafts WHERE id=?", (draft_id,)
        ).fetchone()["c"] == 0

    # 重复升正不得再造正式批
    r = client.post(f"/api/lots/shadow-draft/{draft_id}/promote", headers=h)
    assert r.status_code == 404, r.text
