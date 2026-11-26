"""记录抽取与同步游标的领域路由。

通用资源路由只负责 CRUD 与状态流转；游标领取、完成确认、断线续办、
进度核对这些带业务口径的操作走这里，路由层不做业务判断，全部委托领域服务。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import ClaimPayload, CompletePayload, DisconnectPayload, SettlePayload
from app.services.record_extract import RecordExtractService
from app.services.sync_cursor import SyncCursorService

router = APIRouter(prefix="/api", tags=["抽取断点与游标核对"])

record_service = RecordExtractService()
cursor_service = SyncCursorService()


def _require_job(entry_id: int) -> dict[str, Any]:
    entry = record_service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"抽取作业 {entry_id} 不存在或已归档")
    return entry


# ---- 记录抽取作业：领取回执 / 完成确认 / 断线续办 ----

@router.post("/record_extract/{entry_id}/claim")
def claim_interval(entry_id: int, payload: ClaimPayload) -> dict[str, Any]:
    """启动或续办作业，领取区间并出具游标回执（含来源、实体、实际区间）。"""
    _require_job(entry_id)
    return record_service.claim_interval(entry_id, payload.range_from, payload.range_to)


@router.post("/record_extract/{entry_id}/resume")
def resume_disconnected(entry_id: int) -> dict[str, Any]:
    """找回断线作业自己的待补区间并重新领取。"""
    _require_job(entry_id)
    return record_service.resume_disconnected(entry_id)


@router.post("/record_extract/{entry_id}/disconnect")
def mark_disconnected(entry_id: int, payload: DisconnectPayload) -> dict[str, Any]:
    """登记提交前断线：未确认区间挂为待补，等待续办找回。"""
    _require_job(entry_id)
    return record_service.mark_disconnected(entry_id, payload.reason or "提交前连接中断")


@router.post("/record_extract/{entry_id}/complete")
def complete_and_advance(entry_id: int, payload: CompletePayload) -> dict[str, Any]:
    """幂等完成确认：资格达标才推进同源同实体游标，迟到结果转待核对。"""
    _require_job(entry_id)
    return record_service.complete_and_advance(entry_id, payload.record_count, payload.receipt_no)


@router.get("/record_extract/{entry_id}/receipts")
def list_receipts(entry_id: int) -> dict[str, Any]:
    """展开作业行的全部领取回执，刷新后仍可凭受理编号找回服务端原件。"""
    _require_job(entry_id)
    return {"items": record_service.list_receipts(entry_id)}


@router.get("/record_extract/{entry_id}/receipts/{receipt_no}")
def get_receipt(entry_id: int, receipt_no: str) -> dict[str, Any]:
    """按受理编号找回单份游标回执。"""
    _require_job(entry_id)
    receipt = record_service.get_receipt(entry_id, receipt_no)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"受理编号 {receipt_no} 的回执不存在")
    return receipt


# ---- 同步游标：进度核对与迟到回执处置 ----

@router.post("/sync_cursor/{entry_id}/verify")
def verify_progress(entry_id: int) -> dict[str, Any]:
    """用游标回执确认实际写入区间，决定下一次可领取位置并记录未提交原因。"""
    if cursor_service.get_entry(entry_id) is None:
        raise HTTPException(status_code=404, detail=f"游标记录 {entry_id} 不存在")
    return cursor_service.verify_progress(entry_id)


@router.post("/sync_cursor/{entry_id}/settle")
def settle_receipt(entry_id: int, payload: SettlePayload) -> dict[str, Any]:
    """处置待核对的迟到完成确认：作废或退回作业重新领取。"""
    if cursor_service.get_entry(entry_id) is None:
        raise HTTPException(status_code=404, detail=f"游标记录 {entry_id} 不存在")
    return cursor_service.settle_receipt(entry_id, payload.receipt_no, payload.decision)
