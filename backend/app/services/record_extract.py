"""记录抽取作业领域服务：管理按游标从源系统抽取主数据记录的作业调度与断点。

数据链路位置：主数据采集层，负责消费源系统登记与同步游标状态，
把抽取产物派发给标准化清洗模块。

领域约定（断点续做口径）：
- 同步游标按「源系统 + 实体编码」双键定位；同源的客户与联系人各自持有
  独立水位，互不串读、互不代推进。
- 一次领取（启动/续办）生成一份游标回执（受理编号），登记实际领取的
  区间 [from, to) 与来源、实体；作业行可随时展开回执核对。
- 只有「领取区间与已确认游标连续且整段抽完」的完成确认才有资格推进游标；
  没抽完的区间不算提交，回执保持待核对并写明未提交原因。
- 完成确认按受理编号幂等：同一作业同一回执再次确认只回原结果，游标绝不
  重复推进；迟到的重复确认标记为待核对，由同步游标页面处置。
- 断线作业的待补区间挂在作业行上，续办时只找回自己的区间重新领取。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 单次领取的默认批量：客户验收场景每次领取 4 条（[cursor, cursor+4)）。
DEFAULT_BATCH_SIZE = 4

# 回执生命周期状态。
RECEIPT_OPEN = "待确认"
RECEIPT_CONFIRMED = "已确认"
RECEIPT_PENDING_REVIEW = "待核对"
RECEIPT_DISCONNECTED = "已断线"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_int(value: Any, default: int = 0) -> int:
    """宽松地把游标值转成整数；样例数据里游标可能是占位字符串。"""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


class RecordExtractService(BaseModuleService):
    MODULE = "record_extract"
    ENTITY = "抽取作业"
    OPERATION_TERM = "抓取"
    LIST_FIELDS = ["作业名称", "源系统", "实体编码", "抽取范围", "游标位置"]
    REQUIRED_FIELDS = ["作业名称", "源系统", "实体编码"]
    STATUS_ORDER = ["待执行", "执行中", "已完成", "抽取失败"]
    ACTION_RULES = {"启动作业": "执行中", "重试抽取": "抽取失败"}
    NEGATIVE_ACTIONS = []

    # ---- 游标定位：必须按 源系统 + 实体编码 双键匹配 ----

    def _find_cursor_row(self, sys_code: str, entity_code: str) -> dict[str, Any] | None:
        return next(
            (
                cur
                for cur in store.rows("sync_cursor")
                if cur.get("源系统") == sys_code and cur.get("实体编码") == entity_code
            ),
            None,
        )

    def _ensure_cursor_row(self, sys_code: str, entity_code: str) -> dict[str, Any]:
        """取同源同实体的游标；不存在则按 0 水位补登一条，绝不借用别的实体。"""
        cursor_row = self._find_cursor_row(sys_code, entity_code)
        if cursor_row is not None:
            return cursor_row
        cursor_rows = store.rows("sync_cursor")
        cursor_row = {
            "id": max((int(r.get("id", 0)) for r in cursor_rows), default=0) + 1,
            "源系统": sys_code,
            "实体编码": entity_code,
            "游标值": "0",
            "推进时间": "",
            "回退标记": "否",
            "status": "正常",
            "pending": False,
            "abnormal": False,
        }
        cursor_rows.append(cursor_row)
        return cursor_row

    def _confirmed_cursor(self, sys_code: str, entity_code: str) -> int:
        cursor_row = self._find_cursor_row(sys_code, entity_code)
        return _to_int(cursor_row.get("游标值"), 0) if cursor_row else 0

    # ---- 领取回执 ----

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """统一动作入口：「启动作业」必须走游标领取并出具回执，不能空转状态。"""
        if action == "启动作业":
            result = self.claim_interval(entry_id)
            if not result.get("ok"):
                return None, result.get("message", "启动失败")
            return result["entry"], result["message"]
        return super().run_action(entry_id, action)

    def _next_receipt_no(self) -> str:
        """生成全模块唯一的受理编号，刷新后服务端仍可凭编号找回原回执。"""
        existing = [
            _to_int(str(r.get("受理编号", "RC-0")).split("-")[-1], 0)
            for job in store.rows(self.MODULE)
            for r in job.get("领取回执", [])
        ]
        return f"RC-{max(existing, default=0) + 1:06d}"

    def _open_receipts(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            r
            for r in entry.get("领取回执", [])
            if r.get("回执状态") in (RECEIPT_OPEN, RECEIPT_DISCONNECTED)
        ]

    # ---- 业务扩展：记录抽取与清洗入链 ----

    def start_with_cursor(self, entry_id: int) -> dict[str, Any]:
        """启动抽取作业：按同源同实体「已确认」的游标水位领取首个区间。

        修复点：旧实现只按源系统取第一条正常游标，会把联系人游标读成客户
        游标；这里强制 源系统 + 实体编码 双键定位。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "抽取作业不存在"}
        return self.claim_interval(entry_id)

    def claim_interval(
        self,
        entry_id: int,
        range_from: int | None = None,
        range_to: int | None = None,
    ) -> dict[str, Any]:
        """启动或续办一个抽取作业，领取一段实际抽取区间并出具游标回执。

        - 不传区间时：从该作业对应实体的已确认游标起跑，按默认批量领取。
        - 断线续办：作业上挂着的待补区间优先，保证找回的是自己的区间。
        - 同一区间被重新领取时，旧的未确认回执转「待核对」，新回执独立受理。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "抽取作业不存在"}

        sys_code = str(entry.get("源系统", ""))
        entity_code = str(entry.get("实体编码", ""))

        # 来源核对：源系统必须处于已接入状态，否则不发回执。
        source = next(
            (
                s
                for s in store.rows("source_system")
                if s.get("系统标识") == sys_code and s.get("status") == "已接入"
            ),
            None,
        )
        if source is None:
            return {"ok": False, "message": f"源系统 {sys_code} 未接入，不能领取抽取区间"}

        cursor_row = self._ensure_cursor_row(sys_code, entity_code)
        confirmed = _to_int(cursor_row.get("游标值"), 0)

        # 续办：优先消费服务端保留的待补区间。
        pending_ranges = entry.setdefault("待补区间", [])
        if range_from is None and range_to is None and pending_ranges:
            pending = pending_ranges.pop(0)
            range_from, range_to = int(pending["from"]), int(pending["to"])

        if range_from is None:
            range_from = confirmed
        if range_to is None:
            range_to = range_from + DEFAULT_BATCH_SIZE
        if range_to <= range_from:
            return {"ok": False, "message": "领取区间无效：结束位置必须大于开始位置"}

        interval = f"[{range_from},{range_to})"

        # 同区间重复领取：旧的未确认回执一律转待核对，等待同步游标页面处置，
        # 避免两份回执同时自认有效。
        for receipt in self._open_receipts(entry):
            if (
                int(receipt.get("区间起", -1)) == range_from
                and int(receipt.get("区间止", -1)) == range_to
            ):
                receipt["回执状态"] = RECEIPT_PENDING_REVIEW
                receipt["未提交原因"] = "同区间已被重新领取，原回执转为待核对"

        receipt_no = self._next_receipt_no()
        receipt = {
            "受理编号": receipt_no,
            "源系统": sys_code,
            "实体编码": entity_code,
            "区间起": range_from,
            "区间止": range_to,
            "领取区间": interval,
            "领取时游标": confirmed,
            "记录数": 0,
            "回执状态": RECEIPT_OPEN,
            "领取时间": _now(),
            "确认时间": "",
            "未提交原因": "",
            "游标是否推进": False,
        }
        entry.setdefault("领取回执", []).append(receipt)
        # 本次领取已覆盖的待补区间必须消费掉，否则下一轮会把旧区间再领一遍。
        entry["待补区间"] = [
            piece
            for piece in entry.get("待补区间", [])
            if not (int(piece["from"]) == range_from and int(piece["to"]) == range_to)
        ]
        entry["游标位置"] = str(confirmed)
        entry["抽取范围"] = interval
        entry["status"] = "执行中"
        entry["pending"] = True
        entry["abnormal"] = False
        return {
            "ok": True,
            "message": f"已领取 {sys_code}/{entity_code} 的抽取区间 {interval}",
            "receipt_no": receipt_no,
            "receipt": receipt,
            "cursor": str(confirmed),
            "from": range_from,
            "to": range_to,
            "entry": entry,
        }

    def resume_disconnected(self, entry_id: int) -> dict[str, Any]:
        """找回断线作业自己的待补区间并重新领取，已确认进度不丢。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "抽取作业不存在"}
        pending_ranges = list(entry.get("待补区间", []))
        open_receipts = self._open_receipts(entry)
        if not pending_ranges and not open_receipts:
            return {
                "ok": False,
                "message": "作业没有断线待补区间，无需续办",
                "pending_ranges": [],
            }
        # 把断线的未确认回执挂回待补区间，确保续办从原区间起跑。
        for receipt in open_receipts:
            if receipt.get("回执状态") == RECEIPT_DISCONNECTED:
                piece = {
                    "from": int(receipt["区间起"]),
                    "to": int(receipt["区间止"]),
                    "receipt_no": receipt["受理编号"],
                }
                if piece not in pending_ranges:
                    pending_ranges.append(piece)
        entry["待补区间"] = pending_ranges
        claim = self.claim_interval(entry_id)
        claim["resumed_pending_ranges"] = pending_ranges
        return claim

    def complete_and_advance(
        self,
        entry_id: int,
        record_count: int,
        receipt_no: str | None = None,
    ) -> dict[str, Any]:
        """完成抽取并按受理编号幂等确认，只有资格达标的回执才能推进游标。

        资格口径（全部满足才推进客户/联系人自己的游标）：
        1. 回执属于本作业且仍处于待确认（断线也算待确认）；
        2. 领取区间起点等于该实体已确认游标（连续，不跳号、不重放）；
        3. 提交记录数等于区间长度（没抽完不算提交）。
        不达标则回执转待核对并记录未提交原因，游标不动。
        同一受理编号重复确认：直接回第一次的结果，游标绝不加第二遍。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "抽取作业不存在"}

        receipts = entry.get("领取回执", [])
        if receipt_no is None:
            # 不传受理编号时取最新一份可确认回执；断线回执仍可补确认（断线也算待确认）。
            target = next(
                (
                    r
                    for r in reversed(receipts)
                    if r.get("回执状态") in (RECEIPT_OPEN, RECEIPT_DISCONNECTED)
                ),
                None,
            )
        else:
            target = next((r for r in receipts if r.get("受理编号") == receipt_no), None)
        if target is None:
            return {"ok": False, "message": "找不到对应的领取回执，无法确认完成"}

        sys_code = str(entry.get("源系统", ""))
        entity_code = str(entry.get("实体编码", ""))
        interval_from = int(target["区间起"])
        interval_to = int(target["区间止"])
        interval_len = interval_to - interval_from

        # 幂等：已确认过的回执再次确认，原样返回，游标不重复推进。
        if target.get("回执状态") == RECEIPT_CONFIRMED:
            return {
                "ok": True,
                "message": "该受理编号已确认过，返回原确认结果，游标不再重复推进",
                "receipt_no": target["受理编号"],
                "write_effective": True,
                "idempotent_replay": True,
                "records": target.get("记录数", 0),
                "cursor": target.get("确认后游标", ""),
                "receipt": target,
            }

        # 迟到/无资格确认：不推进游标，转待核对并写明原因。
        confirmed = self._confirmed_cursor(sys_code, entity_code)
        reasons: list[str] = []
        if interval_from != confirmed:
            reasons.append(
                f"领取起点 {interval_from} 与已确认游标 {confirmed} 不连续"
            )
        if record_count != interval_len:
            reasons.append(
                f"提交 {record_count} 条与领取区间长度 {interval_len} 不一致，区间未抽完"
            )

        target["记录数"] = record_count
        target["确认时间"] = _now()
        if reasons:
            target["回执状态"] = RECEIPT_PENDING_REVIEW
            target["未提交原因"] = "；".join(reasons)
            target["游标是否推进"] = False
            entry["status"] = "执行中"
            entry["pending"] = True
            # 只有区间还落在已确认水位之后（真实缺口）才挂待补；
            # 已被有效确认覆盖的迟到结果只转待核对，由同步游标页面处置，
            # 不能把同一段区间重新排进作业队列。
            if interval_to > confirmed:
                entry.setdefault("待补区间", []).insert(
                    0,
                    {"from": interval_from, "to": interval_to, "receipt_no": target["受理编号"]},
                )
            return {
                "ok": False,
                "message": "完成确认未通过资格核对，游标保持不变：" + "；".join(reasons),
                "receipt_no": target["受理编号"],
                "write_effective": False,
                "pending_review": True,
                "records": record_count,
                "cursor": str(confirmed),
                "reason": target["未提交原因"],
                "receipt": target,
            }

        # 资格达标：只推进 源系统 + 实体编码 完全一致的那条游标。
        cursor_row = self._ensure_cursor_row(sys_code, entity_code)
        new_cursor = interval_to
        cursor_row["游标值"] = str(new_cursor)
        cursor_row["推进时间"] = _now()
        cursor_row["status"] = "正常"
        cursor_row["回退标记"] = "否"

        target["回执状态"] = RECEIPT_CONFIRMED
        target["未提交原因"] = ""
        target["游标是否推进"] = True
        target["确认后游标"] = str(new_cursor)

        entry["游标位置"] = str(new_cursor)
        entry["status"] = "已完成"
        entry["pending"] = False
        # 清掉已被本次确认覆盖的待补区间。
        entry["待补区间"] = [
            piece
            for piece in entry.get("待补区间", [])
            if not (int(piece["from"]) == interval_from and int(piece["to"]) == interval_to)
        ]
        return {
            "ok": True,
            "message": f"受理编号 {target['受理编号']} 确认有效，游标推进至 {new_cursor}",
            "receipt_no": target["受理编号"],
            "write_effective": True,
            "idempotent_replay": False,
            "records": record_count,
            "cursor": str(new_cursor),
            "receipt": target,
        }

    def mark_disconnected(self, entry_id: int, reason: str = "提交前连接中断") -> dict[str, Any]:
        """模拟提交前断线：未确认区间挂为待补，作业回到可续办状态。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "抽取作业不存在"}
        for receipt in self._open_receipts(entry):
            receipt["回执状态"] = RECEIPT_DISCONNECTED
            receipt["未提交原因"] = reason
            piece = {
                "from": int(receipt["区间起"]),
                "to": int(receipt["区间止"]),
                "receipt_no": receipt["受理编号"],
            }
            pending = entry.setdefault("待补区间", [])
            if piece not in pending:
                pending.append(piece)
        entry["status"] = "执行中"
        entry["pending"] = True
        return {
            "ok": True,
            "message": "作业已标记断线，待补区间已保留",
            "pending_ranges": entry.get("待补区间", []),
            "entry": entry,
        }

    def get_receipt(self, entry_id: int, receipt_no: str) -> dict[str, Any] | None:
        """展开作业行的指定游标回执，刷新后凭受理编号找回服务端原件。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return next(
            (r for r in entry.get("领取回执", []) if r.get("受理编号") == receipt_no),
            None,
        )

    def list_receipts(self, entry_id: int) -> list[dict[str, Any]]:
        """列出作业行的全部领取回执（含有效写入与待核对的迟到结果）。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return []
        return list(entry.get("领取回执", []))

    def fail_with_retry(self, entry_id: int, reason: str) -> dict[str, Any]:
        """标记抽取失败并写回游标回退标记（只作用于同源同实体游标）。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "抽取作业不存在"}
        entry["status"] = "抽取失败"
        entry["abnormal"] = True
        cursor_row = self._find_cursor_row(
            str(entry.get("源系统", "")), str(entry.get("实体编码", ""))
        )
        if cursor_row is not None:
            cursor_row["回退标记"] = "是"
            cursor_row["status"] = "已回退"
        return {"ok": False, "message": f"抽取失败: {reason}", "retry_hint": "可执行重试抽取"}

    def dispatch_cleanse(self, entry_id: int) -> int:
        """把抽取结果派发给标准化清洗模块。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None or entry.get("status") != "已完成":
            return 0
        rules = store.rows("std_cleanse")
        enabled = [r for r in rules if r.get("status") == "已启用"
                   and r.get("实体编码") == entry.get("实体编码")]
        dispatched = 0
        for rule in enabled:
            rule.setdefault("待清洗批次", []).append(entry.get("作业名称", ""))
            dispatched += 1
        return dispatched

    def consume_source_config(self, entry_id: int) -> dict[str, Any] | None:
        """读取源系统登记信息，确认抽取目标可用。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        sys_code = entry.get("源系统", "")
        return next((s for s in store.rows("source_system")
                     if s.get("系统标识") == sys_code and s.get("status") == "已接入"), None)

    def batch_extract(self, sys_code: str, entity_code: str, ranges: list[str]) -> list[int]:
        """批量创建抽取作业，一次提交整组作业。"""
        jobs = store.rows(self.MODULE)
        created: list[int] = []
        for rng in ranges:
            job_id = max((int(r.get("id", 0)) for r in jobs), default=0) + 1
            jobs.append({
                "id": job_id,
                "作业名称": f"batch-{entity_code}-{job_id}",
                "源系统": sys_code,
                "实体编码": entity_code,
                "抽取范围": rng,
                "游标位置": "0",
                "status": "待执行",
                "pending": True,
                "abnormal": False,
                "待补区间": [],
                "领取回执": [],
            })
            created.append(job_id)
        return created
