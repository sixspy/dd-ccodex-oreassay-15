"""化验台总览。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import PRODUCT_META, connect, rows_to_list
from models import H3_CANDIDATES, SKELETON

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(user=Depends(current_user)):
    with connect() as conn:
        def c(sql: str, args=()) -> int:
            return conn.execute(sql, args).fetchone()[0]

        lots_by = {
            r["status"]: r["c"]
            for r in conn.execute("SELECT status, COUNT(*) c FROM ore_lots GROUP BY status").fetchall()
        }
        samples_sealed = c("SELECT COUNT(*) FROM sample_seals WHERE status='sealed'")
        samples_draft = c("SELECT COUNT(*) FROM sample_seals WHERE status='draft'")
        official_certs = c(
            "SELECT COUNT(*) FROM grade_certs WHERE cert_kind='official' AND status='active'"
        )
        moisture_locked = c("SELECT COUNT(*) FROM moisture_cuts WHERE status='locked'")
        settle_posted = c("SELECT COUNT(*) FROM settle_tonnes WHERE status='posted'")
        ship_released = c("SELECT COUNT(*) FROM ship_releases WHERE status='released'")
        pending_assay = c("SELECT COUNT(*) FROM assay_runs WHERE status='running'")
        # oreassay-15：停役矿山与待复役影子草案单列，不并入正式矿批，防总览假绿
        inactive_mines = c("SELECT COUNT(*) FROM mines WHERE status='inactive'")
        shadow_drafts = c(
            "SELECT COUNT(*) FROM lot_shadow_drafts WHERE status='shadow_draft'"
        )
        inactive_detail = rows_to_list(
            conn.execute(
                "SELECT code, name, status, inactive_at FROM mines "
                "WHERE status='inactive' ORDER BY id"
            ).fetchall()
        )
        return {
            "product": PRODUCT_META["name"],
            "domain": PRODUCT_META["domain"],
            "sub": PRODUCT_META["sub"],
            "skeleton": SKELETON,
            "h3_candidates": list(H3_CANDIDATES),
            "mines": c("SELECT COUNT(*) FROM mines"),
            "ore_lots": c("SELECT COUNT(*) FROM ore_lots"),
            "lots_by_status": lots_by,
            "samples_sealed": samples_sealed,
            "samples_draft": samples_draft,
            "official_grade_certs": official_certs,
            "moisture_locked": moisture_locked,
            "settle_posted": settle_posted,
            "ship_released": ship_released,
            "assay_running": pending_assay,
            "open_rejects": c("SELECT COUNT(*) FROM reject_reasays WHERE status='open'"),
            "lab_benches": c("SELECT COUNT(*) FROM lab_benches"),
            "inactive_mines": inactive_mines,
            "lot_shadow_drafts_pending": shadow_drafts,
            "inactive_mine_codes": [r["code"] for r in inactive_detail],
            "inactive_mine_detail": inactive_detail,
        }