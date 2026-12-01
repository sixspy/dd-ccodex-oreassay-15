"""审计日志只读 — 含 oreassay-15 停矿开批专卷。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list
from models import MINE_OFF_ACTIONS, MINE_OFF_CASE

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(
    user=Depends(current_user),
    action: str | None = Query(None),
    limit: int = Query(200, le=500),
):
    with connect() as conn:
        q = "SELECT * FROM audit_logs WHERE 1=1"
        args: list = []
        if action:
            q += " AND action LIKE ?"
            args.append(f"%{action}%")
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/mine-off")
def mine_off_case_file(
    user=Depends(current_user),
    limit: int = Query(500, le=1000),
):
    """停矿开批闸案专卷：只核停役矿山批流封相关动作，案签 oreassay-15。"""
    with connect() as conn:
        marks = ",".join("?" for _ in MINE_OFF_ACTIONS)
        q = (
            "SELECT * FROM audit_logs WHERE action IN (" + marks + ") "
            "ORDER BY id DESC LIMIT ?"
        )
        rows = rows_to_list(conn.execute(q, (*MINE_OFF_ACTIONS, limit)).fetchall())
        return [
            {**r, "case": MINE_OFF_CASE, "mutex_key": "停矿开批互斥"}
            for r in rows
        ]
