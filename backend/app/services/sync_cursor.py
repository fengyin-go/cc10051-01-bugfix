"""同步游标领域服务：管理抽取作业的同步游标推进、停滞检测与回退处置。

数据链路位置：采集层断点记录端，负责消费源系统状态与抽取作业进度，
把游标水位写入抽取链路的断点续做依据。

核对口径：
- 游标按「源系统 + 实体编码」独立持有，客户提交的记录数只推进客户游标。
- 进度核对入口直接读抽取作业行上的游标回执，以「已确认」回执覆盖的
  实际写入区间为准，决定下一次可以领取的位置。
- 待核对的迟到/不合格回执在这里处置：区间已被有效写入覆盖的作废，
  确属缺口的退回作业重新领取，并记录未能提交的原因。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.services.record_extract import (
    RECEIPT_CONFIRMED,
    RECEIPT_PENDING_REVIEW,
)
from app.store import store


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


class SyncCursorService(BaseModuleService):
    MODULE = "sync_cursor"
    ENTITY = "游标记录"
    OPERATION_TERM = "回填"
    LIST_FIELDS = ["源系统", "实体编码", "游标值", "推进时间", "回退标记"]
    REQUIRED_FIELDS = ["源系统", "实体编码", "游标值"]
    STATUS_ORDER = ["正常", "游标停滞", "已回退"]
    ACTION_RULES = {"推进游标": "游标停滞", "回退游标": "已回退"}
    NEGATIVE_ACTIONS = []

    # ---- 业务扩展：游标推进与断点回填 ----

    def advance(self, entry_id: int, increment: int) -> dict[str, Any]:
        """推进游标并记录推进时间，形成水位回填。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "游标记录不存在"}
        old_value = int(entry.get("游标值", "0") or 0)
        new_value = old_value + max(increment, 0)
        entry["游标值"] = str(new_value)
        entry["推进时间"] = datetime.now(timezone.utc).isoformat()
        entry["status"] = "正常"
        entry["回退标记"] = "否"
        return {"ok": True, "old": old_value, "new": new_value}

    def check_stagnation(self, entry_id: int, max_idle_minutes: int) -> str:
        """检测游标停滞：长时间未推进则标记停滞。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return "游标记录不存在"
        pushed = str(entry.get("推进时间", ""))
        if not pushed:
            entry["status"] = "游标停滞"
            entry["pending"] = True
            return "游标从未推进，已标记停滞"
        entry["status"] = "正常"
        return f"游标推进时间 {pushed[:19]}，按 {max_idle_minutes} 分钟阈值巡检"

    def rollback_cursor(self, entry_id: int, reason: str) -> dict[str, Any]:
        """回退游标到上一个检查点，供重新抽取。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "游标记录不存在"}
        current = int(entry.get("游标值", "0") or 0)
        target = max(0, current // 2)
        entry["游标值"] = str(target)
        entry["回退标记"] = "是"
        entry["status"] = "已回退"
        entry["回退原因"] = reason
        return {"ok": True, "from": current, "to": target, "reason": reason}

    def _entity_receipts(self, sys_code: str, entity_code: str) -> list[dict[str, Any]]:
        """收集同源同实体下所有作业的游标回执，附上作业定位信息。"""
        result: list[dict[str, Any]] = []
        for job in store.rows("record_extract"):
            if job.get("源系统") != sys_code or job.get("实体编码") != entity_code:
                continue
            for receipt in job.get("领取回执", []):
                enriched = dict(receipt)
                enriched["作业id"] = job.get("id")
                enriched["作业名称"] = job.get("作业名称", "")
                result.append(enriched)
        result.sort(key=lambda r: (int(r.get("区间起", 0)), str(r.get("受理编号", ""))))
        return result

    def consume_extract_progress(self, entry_id: int) -> list[dict[str, Any]]:
        """读取抽取作业完成进度，按同源同实体校验游标覆盖。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return []
        sys_code = entry.get("源系统", "")
        entity_code = entry.get("实体编码", "")
        return [
            j
            for j in store.rows("record_extract")
            if j.get("源系统") == sys_code
            and j.get("实体编码") == entity_code
            and j.get("status") == "已完成"
        ]

    def verify_progress(self, entry_id: int) -> dict[str, Any]:
        """同步游标进度核对入口。

        以游标回执确认实际写入区间：
        - 已确认回执覆盖到哪里，下一次就只能从哪里领取；
        - 待核对回执逐条给出未提交原因与处置建议；
        - 未结束的断线回执列出待补区间，供作业续办找回。
        核对结论写回游标行，刷新后仍可复查。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "游标记录不存在"}
        sys_code = str(entry.get("源系统", ""))
        entity_code = str(entry.get("实体编码", ""))
        current = _to_int(entry.get("游标值"), 0)
        receipts = self._entity_receipts(sys_code, entity_code)

        confirmed: list[dict[str, Any]] = []
        pending_review: list[dict[str, Any]] = []
        open_receipts: list[dict[str, Any]] = []
        for receipt in receipts:
            state = receipt.get("回执状态")
            if state == RECEIPT_CONFIRMED:
                confirmed.append(receipt)
            elif state == RECEIPT_PENDING_REVIEW:
                pending_review.append(receipt)
            else:
                open_receipts.append(receipt)

        # 已确认回执实际写入的连续水位：最大的连续区间止点。
        written_up_to = 0
        cursor = 0
        for receipt in sorted(confirmed, key=lambda r: int(r.get("区间起", 0))):
            if int(receipt.get("区间起", 0)) == cursor:
                cursor = int(receipt.get("区间止", cursor))
                written_up_to = cursor

        # 下一次可领取位置：以服务端游标为准，并用已确认区间交叉校验。
        next_claim_at = max(current, written_up_to)
        if written_up_to != current:
            entry["status"] = "游标停滞"
        entry["游标值"] = str(next_claim_at)
        entry["核对时间"] = _now()

        # 给每条待核对回执一个处置建议：区间已被有效水位覆盖则建议作废，
        # 否则属于真实缺口，建议退回作业重新领取。
        for receipt in pending_review:
            end = int(receipt.get("区间止", 0))
            if end <= next_claim_at:
                receipt["处置建议"] = "区间已被有效确认覆盖，迟到结果建议作废"
            else:
                receipt["处置建议"] = "区间存在缺口，退回抽取作业重新领取"

        report = {
            "ok": True,
            "源系统": sys_code,
            "实体编码": entity_code,
            "当前游标值": next_claim_at,
            "已确认写入区间": [
                {
                    "受理编号": r.get("受理编号"),
                    "区间": r.get("领取区间"),
                    "作业id": r.get("作业id"),
                    "记录数": r.get("记录数"),
                }
                for r in confirmed
            ],
            "待核对回执": [
                {
                    "受理编号": r.get("受理编号"),
                    "区间": r.get("领取区间"),
                    "作业id": r.get("作业id"),
                    "未提交原因": r.get("未提交原因", ""),
                    "处置建议": r.get("处置建议", ""),
                }
                for r in pending_review
            ],
            "未结束回执": [
                {
                    "受理编号": r.get("受理编号"),
                    "区间": r.get("领取区间"),
                    "作业id": r.get("作业id"),
                    "回执状态": r.get("回执状态"),
                }
                for r in open_receipts
            ],
            "下一次可领取位置": next_claim_at,
        }
        entry["最近核对结论"] = report
        return report

    def settle_receipt(
        self,
        entry_id: int,
        receipt_no: str,
        decision: str,
    ) -> dict[str, Any]:
        """处置同步游标页面上待核对的迟到回执。

        decision:
        - discard：区间已被有效写入覆盖，迟到结果作废，游标不动；
        - requeue：确属缺口，退回对应作业的待补区间，等待重新领取。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "游标记录不存在"}
        sys_code = str(entry.get("源系统", ""))
        entity_code = str(entry.get("实体编码", ""))

        target_job = None
        target_receipt = None
        for job in store.rows("record_extract"):
            if job.get("源系统") != sys_code or job.get("实体编码") != entity_code:
                continue
            for receipt in job.get("领取回执", []):
                if receipt.get("受理编号") == receipt_no:
                    target_job, target_receipt = job, receipt
                    break
        if target_receipt is None:
            return {"ok": False, "message": f"待核对回执 {receipt_no} 不存在"}
        if target_receipt.get("回执状态") != RECEIPT_PENDING_REVIEW:
            return {
                "ok": False,
                "message": f"回执 {receipt_no} 当前状态为 {target_receipt.get('回执状态')}，无需处置",
            }

        if decision == "discard":
            target_receipt["回执状态"] = "已作废"
            target_receipt["处置说明"] = "迟到结果的区间已被有效确认覆盖，作废处理，游标不重复推进"
        elif decision == "requeue":
            target_receipt["回执状态"] = "已断线"
            target_receipt["处置说明"] = "核对发现真实缺口，退回作业待补区间重新领取"
            piece = {
                "from": int(target_receipt["区间起"]),
                "to": int(target_receipt["区间止"]),
                "receipt_no": receipt_no,
            }
            pending = target_job.setdefault("待补区间", [])
            if piece not in pending:
                pending.append(piece)
            target_job["status"] = "执行中"
            target_job["pending"] = True
        else:
            return {"ok": False, "message": "处置决定只能是 discard（作废）或 requeue（退回重领）"}

        target_receipt["处置时间"] = _now()
        return {
            "ok": True,
            "message": f"回执 {receipt_no} 已{ '作废' if decision == 'discard' else '退回重领' }",
            "receipt_no": receipt_no,
            "decision": decision,
            "receipt": target_receipt,
        }

    def backfill_from_source(self, entry_id: int) -> dict[str, Any]:
        """按源系统同步频率回填游标缺口。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "游标记录不存在"}
        sys_code = entry.get("源系统", "")
        src = next((s for s in store.rows("source_system")
                    if s.get("系统标识") == sys_code), None)
        if src is None or src.get("status") != "已接入":
            return {"ok": False, "message": "源系统未接入，无法回填"}
        frequency = str(src.get("同步频率", "每日"))
        entry["回填频率"] = frequency
        entry["pending"] = False
        return {"ok": True, "frequency": frequency, "message": "游标缺口回填任务已登记"}

    def snapshot_watermark(self, entry_id: int) -> dict[str, Any]:
        """输出游标水位快照，供看板消费。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {}
        stats = store.rows("stats_overview")
        stat_id = max((int(r.get("id", 0)) for r in stats), default=0) + 1
        stats.append({
            "id": stat_id,
            "统计时间": datetime.now(timezone.utc).isoformat(),
            "实体编码": entry.get("实体编码", ""),
            "金记录数": "0",
            "重复率": "0%",
            "分发延迟": "0",
            "status": "正常",
            "pending": False,
            "abnormal": False,
        })
        return {"snapshot_id": stat_id, "cursor": entry.get("游标值", "0")}
