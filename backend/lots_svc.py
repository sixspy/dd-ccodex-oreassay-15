"""矿批台账 — 含 oreassay-15 停矿开批闸。"""
from __future__ import annotations

import sqlite3
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from locks import release, try_acquire
from models import MINE_OFF_CASE, MINE_OFF_MUTEX_KEY

router = APIRouter(prefix="/api/lots", tags=["lots"])

# 进程级互斥：同进程并发双抢先在内存层串行（SQLite 事务锁对同进程多连接不可靠），
# 跨进程/多实例仍由 BEGIN IMMEDIATE + lock_events 占位兜底。
_MUTEX_THREAD_LOCK = threading.Lock()


class LotBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    mine_id: int
    ore_kind: str
    gross_tonnes: float
    note: str = ""


def _mine_row(conn, mine_id: int):
    return conn.execute("SELECT * FROM mines WHERE id=?", (mine_id,)).fetchone()


def _inactive_detail(mine) -> str:
    day = int(mine["inactive_at"]) if mine["inactive_at"] else 0
    return (
        f"矿山 {mine['code']} 已停役（停役日 {day}），禁止新开矿批"
        f"（{MINE_OFF_CASE}：矿山停用后禁止新开矿批）"
    )


def _acquire_case_mutex(conn, holder: str, reason: str) -> None:
    """双层抢「停矿开批互斥」：进程线程锁 + BEGIN IMMEDIATE 短事务，锁痕即时落库。"""
    conn.execute("BEGIN IMMEDIATE")
    if not try_acquire(conn, MINE_OFF_MUTEX_KEY, holder, reason):
        conn.rollback()
        raise HTTPException(409, f"停矿开批互斥占用中，开批争用败者不得落正式批（{MINE_OFF_CASE}）")
    conn.commit()


def _record_lose(conn, holder: str, target: str, mine) -> None:
    audit(
        conn,
        holder,
        "lot.open_contention_lose",
        target,
        f"争用键 {MINE_OFF_MUTEX_KEY} 占用，败者零正式改 {MINE_OFF_CASE}",
    )
    if mine and mine["status"] == "inactive":
        day = int(mine["inactive_at"]) if mine["inactive_at"] else 0
        audit(
            conn,
            holder,
            "lot.deny_mine_off",
            mine["code"],
            f"争用败者拒开批号 {target} 停役日 {day} {MINE_OFF_CASE}",
        )
    conn.commit()


def _try_enter_mutex(conn, holder: str, reason: str, target: str, mine):
    """非阻塞抢进程锁并落库锁痕；败者留痕后抛 409。返回时已持锁。"""
    if not _MUTEX_THREAD_LOCK.acquire(blocking=False):
        _record_lose(conn, holder, target, mine)
        raise HTTPException(
            409, f"停矿开批互斥占用中，开批争用败者不得落正式批（{MINE_OFF_CASE}）"
        )
    try:
        _acquire_case_mutex(conn, holder, reason)
    except HTTPException:
        _MUTEX_THREAD_LOCK.release()
        _record_lose(conn, holder, target, mine)
        raise


def _exit_mutex(conn, holder: str) -> None:
    try:
        release(conn, MINE_OFF_MUTEX_KEY, holder)
        conn.commit()
    finally:
        _MUTEX_THREAD_LOCK.release()


@router.get("")
def list_lots(
    user=Depends(current_user),
    mine_id: int | None = Query(None),
    status: str | None = Query(None),
):
    # 正式矿批册只读 ore_lots；影子草案走独立端点，禁混入正式册冒充
    with connect() as conn:
        q = "SELECT l.*, m.name mine_name FROM ore_lots l JOIN mines m ON m.id=l.mine_id WHERE 1=1"
        args: list = []
        if mine_id:
            q += " AND l.mine_id=?"
            args.append(mine_id)
        if status:
            q += " AND l.status=?"
            args.append(status)
        q += " ORDER BY l.id DESC"
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/shadow-draft")
def list_shadow_drafts(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute("SELECT * FROM lot_shadow_drafts ORDER BY id DESC").fetchall()
        )


@router.get("/{lot_id}")
def get_lot(lot_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute(
            "SELECT l.*, m.name mine_name FROM ore_lots l JOIN mines m ON m.id=l.mine_id WHERE l.id=?",
            (lot_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "矿批不存在")
        return row_to_dict(row)


@router.post("")
def create_lot(body: LotBody, user=Depends(require_roles("assayer", "admin"))):
    """甲路径：停矿山新开批整笔拒写，矿批正式册禁止增号。

    争用占位键「停矿开批互斥」：双抢败者不得落正式批，痕可稽。
    """
    holder = user["username"]
    with connect() as conn:
        _try_enter_mutex(
            conn, holder, "停矿开批互斥·正式开批", body.code, _mine_row(conn, body.mine_id)
        )
        try:
            mine = _mine_row(conn, body.mine_id)
            if not mine:
                raise HTTPException(404, "矿山不存在")
            if mine["status"] == "inactive":
                # 拒开须写矿山码与停役日：target 落矿山码，detail 带停役日与案签
                day = int(mine["inactive_at"]) if mine["inactive_at"] else 0
                audit(
                    conn,
                    holder,
                    "lot.deny_mine_off",
                    mine["code"],
                    f"拒开批号 {body.code} 停役日 {day} {MINE_OFF_CASE}",
                )
                conn.commit()
                raise HTTPException(409, _inactive_detail(mine))
            if conn.execute("SELECT id FROM ore_lots WHERE code=?", (body.code,)).fetchone():
                raise HTTPException(409, "矿批号重复")
            try:
                cur = conn.execute(
                    "INSERT INTO ore_lots(code,mine_id,ore_kind,gross_tonnes,status,sampled_at,note) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (body.code, body.mine_id, body.ore_kind, body.gross_tonnes,
                     "open", time.time(), body.note),
                )
            except sqlite3.IntegrityError as exc:
                # 本地库冻结触发器兜底（绕过鉴权直插亦拦）
                conn.rollback()
                audit(
                    conn, holder, "lot.deny_mine_off",
                    mine["code"], f"本地库冻结触发器 {MINE_OFF_CASE}: {exc}",
                )
                conn.commit()
                raise HTTPException(
                    409, f"停矿山禁止新开矿批，正式册写入被库级闸拦停（{MINE_OFF_CASE}）"
                )
            lid = cur.lastrowid
            audit(conn, holder, "lot.create", body.code, f"{body.gross_tonnes}t")
            record_change(conn, "ore_lots", lid, "status", "", "open", holder)
            conn.commit()
        finally:
            _exit_mutex(conn, holder)
        return get_lot(lid, user)


@router.post("/shadow-draft", status_code=201)
def create_shadow_draft(body: LotBody, user=Depends(require_roles("assayer", "admin"))):
    """乙路径：停矿山开批意图只落影子批草案，正式批区 ore_lots 零改。"""
    holder = user["username"]
    with connect() as conn:
        _try_enter_mutex(
            conn, holder, "停矿开批互斥·影子草案", body.code, _mine_row(conn, body.mine_id)
        )
        try:
            mine = _mine_row(conn, body.mine_id)
            if not mine:
                raise HTTPException(404, "矿山不存在")
            # 两边口径不混用：影子草案只接停矿山；在役矿山走正式开批
            if mine["status"] != "inactive":
                raise HTTPException(409, "在役矿山不得落影子批草案，请走正式开批")
            if conn.execute("SELECT id FROM ore_lots WHERE code=?", (body.code,)).fetchone():
                raise HTTPException(409, "矿批号已在正式册")
            if conn.execute(
                "SELECT id FROM lot_shadow_drafts WHERE code=?", (body.code,)
            ).fetchone():
                raise HTTPException(409, "影子批号重复")
            now = time.time()
            cur = conn.execute(
                "INSERT INTO lot_shadow_drafts(code,mine_id,mine_code,ore_kind,gross_tonnes,"
                "status,drafted_at,drafted_by,note) VALUES(?,?,?,?,?,?,?,?,?)",
                (body.code, body.mine_id, mine["code"], body.ore_kind, body.gross_tonnes,
                 "shadow_draft", now, holder, body.note),
            )
            did = cur.lastrowid
            audit(
                conn, holder, "lot.shadow_draft", body.code,
                f"停矿山 {mine['code']} 开批意图落影子草案，正式批区零改 {MINE_OFF_CASE}",
            )
            record_change(conn, "lot_shadow_drafts", did, "status", "", "shadow_draft", holder)
            conn.commit()
        finally:
            _exit_mutex(conn, holder)
        return {
            "id": did,
            "code": body.code,
            "mine_id": body.mine_id,
            "mine_code": mine["code"],
            "ore_kind": body.ore_kind,
            "gross_tonnes": body.gross_tonnes,
            "status": "shadow_draft",
            "drafted_at": now,
        }


@router.post("/shadow-draft/{draft_id}/promote")
def promote_shadow_draft(draft_id: int, user=Depends(require_roles("assayer", "admin"))):
    """复役后原子升正：同事务写正式册并清影子；未复役拒升，禁影子冒充正式。"""
    holder = user["username"]
    with connect() as conn:
        _try_enter_mutex(conn, holder, "停矿开批互斥·原子升正", str(draft_id), None)
        try:
            draft = conn.execute(
                "SELECT * FROM lot_shadow_drafts WHERE id=?", (draft_id,)
            ).fetchone()
            if not draft:
                raise HTTPException(404, "影子批草案不存在或已升正")
            mine = _mine_row(conn, draft["mine_id"])
            if mine["status"] == "inactive":
                raise HTTPException(409, _inactive_detail(mine).replace("禁止新开矿批", "影子批不得升正"))
            if conn.execute("SELECT id FROM ore_lots WHERE code=?", (draft["code"],)).fetchone():
                raise HTTPException(409, "正式册已存在同号矿批")
            now = time.time()
            # 原子升正：正式册插入与影子删除同一事务
            cur = conn.execute(
                "INSERT INTO ore_lots(code,mine_id,ore_kind,gross_tonnes,status,sampled_at,note) "
                "VALUES(?,?,?,?,?,?,?)",
                (draft["code"], draft["mine_id"], draft["ore_kind"], draft["gross_tonnes"],
                 "open", now, f"影子草案 {draft['code']} 复役原子升正"),
            )
            lid = cur.lastrowid
            conn.execute("DELETE FROM lot_shadow_drafts WHERE id=?", (draft_id,))
            audit(
                conn, holder, "lot.promote_shadow", draft["code"],
                f"复役后原子升正正式批 id={lid} {MINE_OFF_CASE}",
            )
            record_change(conn, "ore_lots", lid, "status", "shadow_draft", "open", holder)
            conn.commit()
        finally:
            _exit_mutex(conn, holder)
        return get_lot(lid, user)


@router.post("/{lot_id}/mark-assaying")
def mark_assaying(lot_id: int, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿批不存在")
        if row["status"] != "open":
            raise HTTPException(409, "仅开放矿批可进入化验中")
        conn.execute("UPDATE ore_lots SET status='assaying' WHERE id=?", (lot_id,))
        record_change(conn, "ore_lots", lot_id, "status", row["status"], "assaying", user["username"])
        audit(conn, user["username"], "lot.assaying", row["code"], "进入化验")
        conn.commit()
        return get_lot(lot_id, user)
