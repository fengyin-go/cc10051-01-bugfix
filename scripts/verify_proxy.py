# 经 Vite 代理（5201）跑完整链路，等价于浏览器同源访问
import json, urllib.request
from urllib.parse import urlencode
BASE = "http://127.0.0.1:5201/api"
def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode())
def q(mod, **f):
    return call("GET", f"/{mod}?" + urlencode(f))

s = call("POST", "/source_system", {"values": {"系统标识": "SHOP", "系统名称": "门店系统",
    "数据域": "d", "同步频率": "实时", "责任人": "w"}})
sid = s["entry"]["id"]
call("POST", f"/source_system/{sid}/actions", {"action": "接入系统"})
for ent, v in [("CUST", "100"), ("PERSON", "900")]:
    call("POST", "/sync_cursor", {"values": {"源系统": "SHOP", "实体编码": ent,
         "游标值": v, "推进时间": "", "回退标记": "否"}})
cids = {r["实体编码"]: r["id"] for r in q("sync_cursor", **{"源系统": "SHOP"})["items"]}
job = call("POST", "/record_extract", {"values": {"作业名称": "门店客户", "源系统": "SHOP",
    "实体编码": "CUST", "抽取范围": "", "游标位置": ""}})["entry"]
c1 = call("POST", f"/record_extract/{job['id']}/claim", {})
r1 = c1["receipt_no"]
call("POST", f"/record_extract/{job['id']}/disconnect", {})
c2 = call("POST", f"/record_extract/{job['id']}/claim", {"range_from": 100, "range_to": 104})
r2 = c2["receipt_no"]
ok = call("POST", f"/record_extract/{job['id']}/complete", {"record_count": 4, "receipt_no": r2})
late = call("POST", f"/record_extract/{job['id']}/complete", {"record_count": 4, "receipt_no": r1})
rep = call("POST", f"/sync_cursor/{cids['CUST']}/verify", {})
settle = call("POST", f"/sync_cursor/{cids['CUST']}/settle", {"receipt_no": r1, "decision": "discard"})
receipts = call("GET", f"/record_extract/{job['id']}/receipts")["items"]
state = {r["实体编码"]: r["游标值"] for r in q("sync_cursor", **{"源系统": "SHOP"})["items"]}

assert ok["ok"] and ok["cursor"] == "104"
assert not late["ok"] and late["pending_review"]
assert rep["下一次可领取位置"] == 104
assert settle["receipt"]["回执状态"] == "已作废"
assert state == {"CUST": "104", "PERSON": "900"}, state
assert {r["受理编号"]: r["回执状态"] for r in receipts} == {r1: "已作废", r2: "已确认"}
print("代理链路终态：", state)
print("回执：", [(r["受理编号"], r["回执状态"], r["领取区间"]) for r in receipts])
print("\n经 Vite 代理的全链路验收通过 ✅")
