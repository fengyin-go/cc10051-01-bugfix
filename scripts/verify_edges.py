import sys
sys.path.insert(0, "/workspace/backend")
from app.store import store
from app.services.record_extract import RecordExtractService
from app.services.sync_cursor import SyncCursorService

rs, cs = RecordExtractService(), SyncCursorService()

# 接入源系统
store.rows("source_system").append({"id": 201, "status": "已接入", "pending": False,
    "abnormal": False, "系统标识": "ERP", "系统名称": "ERP", "数据域": "x",
    "同步频率": "每日", "责任人": "z"})
# 只有联系人游标在 500，没有客户游标 —— 旧逻辑会把 500 错读给客户
store.rows("sync_cursor").append({"id": 301, "status": "正常", "pending": False,
    "abnormal": False, "源系统": "ERP", "实体编码": "CONTACT", "游标值": "500",
    "推进时间": "", "回退标记": "否"})

job, _ = rs.create_entry({"作业名称": "ERP客户", "源系统": "ERP", "实体编码": "CUSTOMER",
                          "抽取范围": "", "游标位置": ""})
# 1) 通用动作入口「启动作业」也必须出具回执，且从 0 起跑，不能读联系人的 500
entry, msg = rs.run_action(job["id"], "启动作业")
receipts = rs.list_receipts(job["id"])
assert len(receipts) == 1 and receipts[0]["区间起"] == 0 and receipts[0]["区间止"] == 4, receipts
assert entry["status"] == "执行中"
print("1) 通用动作启动出具回执，客户从 0 起跑（未误读联系人 500）：", receipts[0]["领取区间"])

# 客户游标自动补登为独立行，联系人游标不受影响
cust_cur = next(c for c in store.rows("sync_cursor") if c["源系统"] == "ERP" and c["实体编码"] == "CUSTOMER")
cont_cur = next(c for c in store.rows("sync_cursor") if c["源系统"] == "ERP" and c["实体编码"] == "CONTACT")
assert cust_cur["游标值"] == "0" and cont_cur["游标值"] == "500"
print("2) 自动补登客户游标=0，联系人游标仍=500")

# 2) 未接入源系统不能领取
bad, _ = rs.create_entry({"作业名称": "无源", "源系统": "GHOST", "实体编码": "CUSTOMER",
                          "抽取范围": "", "游标位置": ""})
res = rs.claim_interval(bad["id"])
assert not res["ok"] and "未接入" in res["message"]
print("3) 未接入源系统拒绝领取：", res["message"])

# 3) requeue 处置：待核对回执若属真实缺口可退回重领
job2, _ = rs.create_entry({"作业名称": "ERP客户2", "源系统": "ERP", "实体编码": "CUSTOMER",
                           "抽取范围": "", "游标位置": ""})
# 手动制造一个落在水位之后的待核对回执（缺口场景）
job2.setdefault("领取回执", []).append({
    "受理编号": "RC-900001", "源系统": "ERP", "实体编码": "CUSTOMER",
    "区间起": 40, "区间止": 44, "领取区间": "[40,44)", "领取时游标": 0,
    "记录数": 4, "回执状态": "待核对", "领取时间": "", "确认时间": "",
    "未提交原因": "模拟缺口", "游标是否推进": False})
cid = cust_cur["id"]
st = cs.settle_receipt(cid, "RC-900001", "requeue")
assert st["ok"]
assert {"from": 40, "to": 44, "receipt_no": "RC-900001"} in job2["待补区间"]
print("4) requeue 把缺口退回作业待补区间：", job2["待补区间"])
# 非法 decision 被拒（用一份仍处于待核对的新回执验证）
job2.setdefault("领取回执", []).append({
    "受理编号": "RC-900002", "源系统": "ERP", "实体编码": "CUSTOMER",
    "区间起": 60, "区间止": 64, "领取区间": "[60,64)", "领取时游标": 0,
    "记录数": 4, "回执状态": "待核对", "领取时间": "", "确认时间": "",
    "未提交原因": "模拟待核对", "游标是否推进": False})
bad_st = cs.settle_receipt(cid, "RC-900002", "nope")
assert not bad_st["ok"] and "discard" in bad_st["message"]
print("5) 非法处置决定被拒：", bad_st["message"])

# 4) 客户确认 4 条只推进客户游标，联系人 500 纹丝不动
rc = rs.list_receipts(job["id"])[0]["受理编号"]
done = rs.complete_and_advance(job["id"], 4, rc)
assert done["ok"] and done["cursor"] == "4"
assert cont_cur["游标值"] == "500" and cust_cur["游标值"] == "4"
print("6) 客户确认后 客户=4 / 联系人=500（互不代推进）")

# 5) 完成确认记录数为 0 或负数的边界（负数被 schema 拦，服务层直接测 0）
job3, _ = rs.create_entry({"作业名称": "ERP客户3", "源系统": "ERP", "实体编码": "CUSTOMER",
                           "抽取范围": "", "游标位置": ""})
c3 = rs.claim_interval(job3["id"])
zero = rs.complete_and_advance(job3["id"], 0, c3["receipt_no"])
assert not zero["ok"] and cust_cur["游标值"] == "4"
print("7) 0 条/未抽完不能确认：", zero["message"])

# 6) verify 核对结论写回游标行，刷新可复查
rep = cs.verify_progress(cid)
assert rep["下一次可领取位置"] == 4
assert cust_cur.get("最近核对结论", {}).get("下一次可领取位置") == 4
print("8) 核对结论已持久化在游标行，下次可领取：", rep["下一次可领取位置"])

print("\n边界用例全部通过 ✅")
