"""矿山主数据。"""
from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from models import MINE_OFF_CASE

router = APIRouter(prefix="/api/mines", tags=["mines"])


class MineBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    name: str
    region: str
    ore_kind: str
    capacity_tpy: float = 0
    status: str = "active"
    note: str = ""


@router.get("")
def list_mines(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM mines ORDER BY id").fetchall())


@router.get("/{mine_id}")
def get_mine(mine_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute("SELECT * FROM mines WHERE id=?", (mine_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿山不存在")
        return row_to_dict(row)


@router.post("")
def create_mine(body: MineBody, user=Depends(require_roles("admin"))):
    with connect() as conn:
        dup = conn.execute("SELECT id FROM mines WHERE code=?", (body.code,)).fetchone()
        if dup:
            raise HTTPException(409, "矿山编码已存在")
        cur = conn.execute(
            "INSERT INTO mines(code,name,region,ore_kind,capacity_tpy,status,note) VALUES(?,?,?,?,?,?,?)",
            (
                body.code,
                body.name,
                body.region,
                body.ore_kind,
                body.capacity_tpy,
                body.status,
                body.note,
            ),
        )
        mid = cur.lastrowid
        audit(conn, user["username"], "mine.create", body.code, body.name)
        record_change(conn, "mines", mid, "status", "", body.status, user["username"])
        conn.commit()
        return get_mine(mid, user)


@router.post("/{mine_id}/suspend")
def suspend_mine(mine_id: int, user=Depends(require_roles("admin"))):
    with connect() as conn:
        row = conn.execute("SELECT * FROM mines WHERE id=?", (mine_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿山不存在")
        conn.execute("UPDATE mines SET status='suspended' WHERE id=?", (mine_id,))
        record_change(conn, "mines", mine_id, "status", row["status"], "suspended", user["username"])
        audit(conn, user["username"], "mine.suspend", row["code"], "暂停供矿")
        conn.commit()
        return {"ok": True, "id": mine_id, "status": "suspended"}


@router.post("/{mine_id}/decommission")
def decommission_mine(mine_id: int, user=Depends(require_roles("admin"))):
    """矿政当班停役令：矿山置 inactive 并记停役日；停役令不撤回则批流止。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM mines WHERE id=?", (mine_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿山不存在")
        if row["status"] == "inactive":
            # 停役令幂等：已停役不重复下发，原样回停役态（当班令不撤回即持续生效）
            return {
                "ok": True,
                "id": mine_id,
                "code": row["code"],
                "status": "inactive",
                "inactive_at": row["inactive_at"],
            }
        now = time.time()
        conn.execute(
            "UPDATE mines SET status='inactive', inactive_at=? WHERE id=?",
            (now, mine_id),
        )
        record_change(conn, "mines", mine_id, "status", row["status"], "inactive", user["username"])
        record_change(conn, "mines", mine_id, "inactive_at", "", str(now), user["username"])
        audit(
            conn,
            user["username"],
            "mine.decommission",
            row["code"],
            f"停役令 {MINE_OFF_CASE} 停役日 {int(now)}：批流止，禁止新开矿批",
        )
        conn.commit()
        return {
            "ok": True,
            "id": mine_id,
            "code": row["code"],
            "status": "inactive",
            "inactive_at": now,
        }


@router.post("/{mine_id}/recommission")
def recommission_mine(mine_id: int, user=Depends(require_roles("admin"))):
    """撤回停役令＝复役：active，清停役日；复役后影子批方可原子升正。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM mines WHERE id=?", (mine_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿山不存在")
        if row["status"] != "inactive":
            raise HTTPException(409, "仅停役矿山可复役")
        conn.execute(
            "UPDATE mines SET status='active', inactive_at=NULL WHERE id=?",
            (mine_id,),
        )
        record_change(conn, "mines", mine_id, "status", "inactive", "active", user["username"])
        audit(
            conn,
            user["username"],
            "mine.recommission",
            row["code"],
            f"撤回停役令复役 {MINE_OFF_CASE}：批流恢复",
        )
        conn.commit()
        return {"ok": True, "id": mine_id, "code": row["code"], "status": "active"}