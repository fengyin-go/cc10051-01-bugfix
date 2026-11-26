"""验收脚本：客户100/联系人900，断线重领+迟到确认，核对幂等与游标隔离。"""
import sys
sys.path.insert(0, "/workspace/backend")

from app.store import store
from app.services.record_extract import RecordExtractService
from app.services.sync_cursor import SyncCursorService

rs = RecordExtractService()
cs = SyncCursorService()

# ---- 准备：接入源系统 CRM、客户/联系人两条游标（100 / 900）----
src_rows = store.rows("source_system")
src_rows.append({"id": 101, "status": "已接入", "pending": False, "abnormal": False,
                 "系统标识": "CRM", "系统名称": "客户关系系统", "数据域": "客户域",
                 "同步频率": "实时", "责任人": "值班组"})
cur_rows = store.rows("sync_cursor")
base_id = max(int(r["id"]) for r in cur_rows) + 1
cur_rows.append({"id": base_id, "status": "正常", "pending": False, "abnormal": False,
                 "源系统": "CRM", "实体编码": "CUSTOMER", "游标值": "100",
                 "推进时间": "2026-11-26T00:00:00+00:00", "回退标记": "否"})
cur_rows.append({"id": base_id + 1, "status": "正常", "pending": False, "abnormal": False,
                 "源系统": "CRM", "实体编码": "CONTACT", "游标值": "900",
                 "推进时间": "2026-11-26T00:00:00+00:00", "回退标记": "否"})
customer_cursor_id, contact_cursor_id = base_id, base_id + 1

# ---- 登记客户作业与联系人作业 ----
cust_job, missing = rs.create_entry({"作业名称": "CRM客户抽取", "源系统": "CRM",
                                     "实体编码": "CUSTOMER", "抽取范围": "", "游标位置": ""})
assert not missing
contact_job, missing = rs.create_entry({"作业名称": "CRM联系人抽取", "源系统": "CRM",
                                        "实体编码": "CONTACT", "抽取范围": "", "游标位置": ""})
assert not missing
cust_id, contact_id = cust_job["id"], contact_job["id"]

# ---- 第一次领取：客户 [100,104) ----
claim1 = rs.claim_interval(cust_id)
assert claim1["ok"], claim1
r1 = claim1["receipt_no"]
assert claim1["from"] == 100 and claim1["to"] == 104, claim1
assert claim1["receipt"]["源系统"] == "CRM" and claim1["receipt"]["实体编码"] == "CUSTOMER"
print(f"[1] 第一次领取 {r1}: {claim1['receipt']['领取区间']} 实体={claim1['receipt']['实体编码']}")

# ---- 提交前断线 ----
disc = rs.mark_disconnected(cust_id)
assert disc["ok"]
assert disc["pending_ranges"] == [{"from": 100, "to": 104, "receipt_no": r1}]
print(f"[2] 断线，待补区间={disc['pending_ranges']}")

# ---- 值班人员重新领取同一段（第二次尝试）----
claim2 = rs.claim_interval(cust_id, 100, 104)
assert claim2["ok"], claim2
r2 = claim2["receipt_no"]
assert r1 != r2
print(f"[3] 重新领取 {r2}: {claim2['receipt']['领取区间']}（旧回执 {r1} 应转待核对）")

# 旧回执状态
old = rs.get_receipt(cust_id, r1)
assert old["回执状态"] == "待核对", old
print(f"    旧回执 {r1} 状态={old['回执状态']} 原因={old['未提交原因']}")

# ---- 第二次尝试先提交 4 条：有效确认，客户游标 100 -> 104 ----
done2 = rs.complete_and_advance(cust_id, 4, r2)
assert done2["ok"], done2
assert done2["write_effective"]
cust_cur = store.find("sync_cursor", customer_cursor_id)
assert cust_cur["游标值"] == "104", cust_cur
print(f"[4] {r2} 确认有效，客户游标 -> {cust_cur['游标值']}")

# ---- 第一次的完成确认迟到：同样 4 条，不能再加一遍 ----
late1 = rs.complete_and_advance(cust_id, 4, r1)
assert not late1["ok"], late1
assert late1["write_effective"] is False
assert late1["pending_review"] is True
assert cust_cur["游标值"] == "104", cust_cur
print(f"[5] 迟到的 {r1} 被拒：{late1['message']}；客户游标仍={cust_cur['游标值']}")
print(f"    未提交原因：{late1['receipt']['未提交原因']}")

# ---- 同一有效回执再次确认：幂等，返回原结果，游标不重复推进 ----
replay = rs.complete_and_advance(cust_id, 4, r2)
assert replay["ok"] and replay["idempotent_replay"], replay
assert cust_cur["游标值"] == "104"
print(f"[6] {r2} 重复确认 -> 幂等回放，游标仍={cust_cur['游标值']}")

# ---- 联系人作业：领取 [900,904)，提交 4 条后模拟未抽完/断线，游标必须仍是 900 ----
c_claim = rs.claim_interval(contact_id)
assert c_claim["from"] == 900 and c_claim["to"] == 904, c_claim
cr = c_claim["receipt_no"]
print(f"[7] 联系人领取 {cr}: {c_claim['receipt']['领取区间']}")
# 没抽完（只交 2 条）不能当作已提交
partial = rs.complete_and_advance(contact_id, 2, cr)
assert not partial["ok"] and partial["write_effective"] is False
contact_cur = store.find("sync_cursor", contact_cursor_id)
assert contact_cur["游标值"] == "900", contact_cur
print(f"[8] 联系人只交2条（区间未抽完）被拒：{partial['message']}")
# 待补区间可找回
job = store.find("record_extract", contact_id)
assert {"from": 900, "to": 904, "receipt_no": cr} in job["待补区间"]
resumed = rs.resume_disconnected(contact_id)
assert resumed["ok"] and resumed["from"] == 900 and resumed["to"] == 904, resumed
print(f"[9] 联系人续办找回待补区间: [{resumed['from']},{resumed['to']})")

# 客户提交不能推进联系人游标，反之亦然
assert contact_cur["游标值"] == "900"
assert cust_cur["游标值"] == "104"
print(f"[10] 游标隔离：客户={cust_cur['游标值']} 联系人={contact_cur['游标值']}")

# ---- 同步游标页面：客户游标核对 ----
report = cs.verify_progress(customer_cursor_id)
assert report["下一次可领取位置"] == 104, report
ids_confirmed = [x["受理编号"] for x in report["已确认写入区间"]]
ids_pending = [x["受理编号"] for x in report["待核对回执"]]
assert r2 in ids_confirmed and r1 in ids_pending, report
print(f"[11] 客户游标核对：有效={ids_confirmed} 待核对={ids_pending} 下次领取={report['下一次可领取位置']}")
for item in report["待核对回执"]:
    print(f"     待核对 {item['受理编号']} {item['区间']} 原因={item['未提交原因']} 建议={item['处置建议']}")

# ---- 处置迟到回执：区间已被覆盖 -> 作废，游标不变 ----
settle = cs.settle_receipt(customer_cursor_id, r1, "discard")
assert settle["ok"] and store.find("sync_cursor", customer_cursor_id)["游标值"] == "104"
print(f"[12] 迟到回执 {r1} 作废处置完成，客户游标仍=104")

# ---- 刷新后凭受理编号找回服务端保留的原件 ----
found = rs.get_receipt(cust_id, r2)
assert found is not None and found["受理编号"] == r2 and found["回执状态"] == "已确认"
found_late = rs.get_receipt(cust_id, r1)
assert found_late["回执状态"] == "已作废"
print(f"[13] 刷新找回：{r2}={found['回执状态']}（有效写入），{r1}={found_late['回执状态']}")

# ---- 联系人游标页面：下次仍从 900 起跑 ----
contact_report = cs.verify_progress(contact_cursor_id)
assert contact_report["下一次可领取位置"] == 900, contact_report
print(f"[14] 联系人游标核对：下次领取位置={contact_report['下一次可领取位置']}")

# ---- 下一轮客户领取必须从 104 起跑 ----
next_claim = rs.claim_interval(cust_id)
assert next_claim["from"] == 104 and next_claim["to"] == 108, next_claim
print(f"[15] 客户下一轮自动领取: [{next_claim['from']},{next_claim['to']})")

print("\n全部验收断言通过 ✅")
