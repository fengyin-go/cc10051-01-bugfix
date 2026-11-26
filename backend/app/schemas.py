"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class ClaimPayload(BaseModel):
    """领取（启动/续办）抽取区间；不传区间时按已确认游标自动领取。"""
    range_from: int | None = None
    range_to: int | None = None


class CompletePayload(BaseModel):
    """完成确认：提交记录数与受理编号，受理编号缺省取最新待确认回执。"""
    record_count: int = Field(ge=0)
    receipt_no: str | None = None


class DisconnectPayload(BaseModel):
    reason: str | None = "提交前连接中断"


class SettlePayload(BaseModel):
    """同步游标页面对待核对回执的处置：discard 作废 / requeue 退回重领。"""
    receipt_no: str
    decision: str
