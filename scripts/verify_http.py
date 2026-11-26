"""通过真实 HTTP 接口（经 urllib 正确百分号编码）复现验收场景。"""
import json
import urllib.request

BASE = "http://127.0.0.1:8021/api"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read().decode())


def query(module, **filters):
    from urllib.parse import urlencode
    return call("GET", f"/{module}?" + urlencode(filters))


# 准备数据
src = call("POST", "/source_system", {"values": {
    "系统标识": "CRM", "系统名称": "客户关系系统", "数据域": "客户域",
    "同步频率": "实时", "责任人": "值班组"}})
sid = src["entry"]["id"]
call("POST", f"/source_system/{sid}/actions", {"action": "接入系统"})
for entity, start in [("CUSTOMER", "100"), ("CONTACT", "900")]:
    call("POST", "/sync_cursor", {"values": {
        "源系统": "CRM", "实体编码": entity, "游标值": start,
        "推进时间": "", "回退标记": "否"}})

curs = {r["实体编码"]: r["id"] for r in query("sync_cursor", **{"源系统": "CRM"})["items"]}
ccid, ctid = curs["CUSTOMER"], curs["CONTACT"]
print("游标行：客户 id=%s 联系人 id=%s" % (ccid, ctid))

# 登记两个作业
cust = call("POST", "/record_extract", {"values": {
    "作业名称": "CRM客户抽取", "源系统": "CRM", "实体编码": "CUSTOMER",
    "抽取范围": "", "游标位置": ""}})["entry"]
cont = call("POST", "/record_extract", {"values": {
    "作业名称": "CRM联系人抽取", "源系统": "CRM", "实体编码": "CONTACT",
    "抽取范围": "", "游标位置": ""}})["entry"]
cust_id, cont_id = cust["id"], cont["id"]

# 1) 首次领取 [100,104)
c1 = call("POST", f"/record_extract/{cust_id}/claim", {})
r1 = c1["receipt_no"]
assert (c1["from"], c1["to"]) == (100, 104)
print("1)", r1, c1["receipt"]["领取区间"], c1["receipt"]["源系统"], c1["receipt"]["实体编码"])

# 2) 断线
d = call("POST", f"/record_extract/{cust_id}/disconnect", {"reason": "提交前断线"})
assert d["pending_ranges"][0]["from"] == 100
print("2) 断线待补：", d["pending_ranges"])

# 3) 重新领取同一段
c2 = call("POST", f"/record_extract/{cust_id}/claim", {"range_from": 100, "range_to": 104})
r2 = c2["receipt_no"]
assert r1 != r2
print("3)", r2, "重新领取；旧回执状态：", call("GET", f"/record_extract/{cust_id}/receipts/{r1}")["回执状态"])

# 4) 第二次尝试先确认 4 条 -> 有效，游标 104
done = call("POST", f"/record_extract/{cust_id}/complete", {"record_count": 4, "receipt_no": r2})
assert done["ok"] and done["write_effective"]
print("4)", r2, "有效确认 -> 客户游标", done["cursor"])

# 5) 迟到的第一次确认 -> 待核对，游标不动
late = call("POST", f"/record_extract/{cust_id}/complete", {"record_count": 4, "receipt_no": r1})
assert not late["ok"] and late["pending_review"]
print("5) 迟到", r1, "->", late["receipt"]["回执状态"], "| 原因：", late["receipt"]["未提交原因"])

# 6) 幂等：r2 再确认一遍
replay = call("POST", f"/record_extract/{cust_id}/complete", {"record_count": 4, "receipt_no": r2})
assert replay["idempotent_replay"]
print("6) 重复确认", r2, "幂等回放，游标=", replay["cursor"])

# 7-9) 联系人：领取 900 段，只交 2 条被拒，续办找回
cc = call("POST", f"/record_extract/{cont_id}/claim", {})
cr = cc["receipt_no"]
assert (cc["from"], cc["to"]) == (900, 904)
part = call("POST", f"/record_extract/{cont_id}/complete", {"record_count": 2, "receipt_no": cr})
assert not part["ok"]
print("7/8) 联系人只交2条被拒：", part["reason"])
resume = call("POST", f"/record_extract/{cont_id}/resume", {})
assert (resume["from"], resume["to"]) == (900, 904)
print("9) 续办找回：", resume["receipt"]["领取区间"])

# 10) 游标隔离终态
rows = {r["实体编码"]: r["游标值"] for r in query("sync_cursor", **{"源系统": "CRM"})["items"]}
assert rows == {"CUSTOMER": "104", "CONTACT": "900"}, rows
print("10) 终态游标：", rows)

# 11) 客户游标页面核对
rep = call("POST", f"/sync_cursor/{ccid}/verify", {})
assert rep["下一次可领取位置"] == 104
print("11) 核对：有效", [x["受理编号"] for x in rep["已确认写入区间"]],
      "待核对", [x["受理编号"] for x in rep["待核对回执"]],
      "下次领取", rep["下一次可领取位置"])
for p in rep["待核对回执"]:
    print("    ", p["受理编号"], p["区间"], "|", p["未提交原因"], "|", p["处置建议"])

# 12) 作废迟到回执
st = call("POST", f"/sync_cursor/{ccid}/settle", {"receipt_no": r1, "decision": "discard"})
assert st["ok"]
print("12) 迟到回执处置：", st["receipt"]["回执状态"])

# 13) 刷新后凭受理编号找回
f2 = call("GET", f"/record_extract/{cust_id}/receipts/{r2}")
f1 = call("GET", f"/record_extract/{cust_id}/receipts/{r1}")
print("13) 刷新找回：", r2, f2["回执状态"], "/", r1, f1["回执状态"])
allr = call("GET", f"/record_extract/{cust_id}/receipts")
print("    作业行两份回执：", [(x["受理编号"], x["回执状态"], x["领取区间"]) for x in allr["items"]])

# 14) 联系人游标页面：下次仍 900
rep2 = call("POST", f"/sync_cursor/{ctid}/verify", {})
assert rep2["下一次可领取位置"] == 900
print("14) 联系人下次领取位置：", rep2["下一次可领取位置"])

# 15) 客户下一轮自动从 104 起跑
nxt = call("POST", f"/record_extract/{cust_id}/claim", {})
assert (nxt["from"], nxt["to"]) == (104, 108)
print("15) 客户下一轮领取：", nxt["receipt"]["领取区间"])

print("\nHTTP 全链路验收通过 ✅")
