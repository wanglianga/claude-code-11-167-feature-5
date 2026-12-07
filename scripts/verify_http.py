#!/usr/bin/env python3
"""HTTP 端到端验证：对正在运行的 FastAPI 服务执行登录/鉴权/自检电池/泄露扫描。

用法：
    # 先启动后端：cd backend && .venv/bin/uvicorn app.main:app --port 8000
    python scripts/verify_http.py [base_url]

仅使用标准库；退出码 0 表示全部通过。
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
MARKER = "LEAK-MARKER-9F3K2-XYZ-内部秘密"
failures: list[str] = []
passes = 0


def call(method: str, path: str, account: str | None = None, body: dict | None = None,
         raw: bool = False):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if account:
        headers["X-Account-Id"] = account
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            text = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8")
        status = e.code
    if raw:
        return status, text
    try:
        return status, json.loads(text)
    except json.JSONDecodeError:
        return status, {"_raw": text[:500]}


def check(name: str, ok: bool, detail: str = "") -> None:
    global passes
    if ok:
        passes += 1
        print(f"  [PASS] {name} {detail}")
    else:
        failures.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    print(f"== HTTP 验证目标：{BASE} ==")
    status, health = call("GET", "/api/health")
    check("健康检查 200", status == 200 and health.get("ok") is True, str(health)[:120])

    status, _ = call("GET", "/api/contracts")
    check("无 X-Account-Id 访问受保护接口返回 401", status == 401, f"status={status}")

    for username in ("officer", "legal", "approver", "counterparty"):
        st, r = call("POST", "/api/auth/login", body={"username": username, "password": "demo1234"})
        check(f"登录 {username}/demo1234", st == 200 and r.get("account", {}).get("role"),
              f"status={st} role={r.get('account', {}).get('role')}")
    st, r = call("POST", "/api/auth/login", body={"username": "officer", "password": "wrong"})
    check("错误密码登录被拒 401", st == 401 and r.get("error", {}).get("code") == "LOGIN_FAILED",
          f"status={st}")

    print("\n== 运行服务端完整自检电池（/api/demo/verify） ==")
    st, rep = call("POST", "/api/demo/verify", body={})
    check("自检接口 200", st == 200, f"status={st}")
    if st == 200:
        check("自检电池 overall_ok=true", rep.get("ok") is True,
              f"{rep.get('passed_checks')}/{rep.get('total_checks')} checks")
        for s in rep.get("scenarios", []):
            check(f"场景 {s['key']}", s.get("ok") is True,
                  f"{sum(1 for c in s['checks'] if c['ok'])}/{len(s['checks'])}"
                  + (f" ERROR={s['error']['message']}" if s.get("error") else ""))
        m = rep.get("metrics", {})
        fp, dp = m.get("full_path", {}), m.get("delta_path", {})
        check("整稿两路计量 60000 字", fp.get("total_document_text_chars") == 60000,
              str(fp.get("total_document_text_chars")))
        check("增量计量 11000 字（改文 1000）",
              dp.get("total_content_text_chars") == 11000 and dp.get("changed_text_total") == 1000,
              str({k: dp.get(k) for k in ("initial_chars", "changed_text_total", "total_content_text_chars")}))

    print("\n== 真实 HTTP 外部视角泄露扫描（对方账号） ==")
    st, lst = call("GET", "/api/contracts", account="acc_counter")
    leak_c = next((c for c in lst.get("contracts", []) if c.get("demo_tag") == "leak_check"), None)
    check("找到泄露演示合同", leak_c is not None, str(leak_c and leak_c["id"]))
    if leak_c:
        cid = leak_c["id"]
        st, detail = call("GET", f"/api/contracts/{cid}", account="acc_counter")
        blob = json.dumps(detail, ensure_ascii=False)
        check("对方合同详情无内部泄露标记", MARKER not in blob and "真实底线是违约金" not in blob,
              f"status={st} bytes={len(blob)}")
        for p in detail.get("packages", []):
            st, pkg = call("GET", f"/api/packages/{p['id']}", account="acc_counter")
            b = json.dumps(pkg, ensure_ascii=False)
            check(f"对方读取包 {p['format']} {p['id'][:12]} 无备注泄露",
                  MARKER not in b and "法务私域" not in b, f"status={st}")
        st, r = call("POST", f"/api/contracts/{cid}/notes", account="acc_counter",
                     body={"content": "counter attempt"})
        check("对方尝试写法务备注被 403", st == 403 and r.get("error", {}).get("code") == "FORBIDDEN_ROLE",
              f"status={st}")
        st, r = call("PATCH", f"/api/contracts/{cid}/clauses/cl_breach", account="acc_counter",
                     body={"text": "hack"})
        check("对方尝试改条款被 403", st == 403, f"status={st}")
        st, raw = call("GET", f"/api/packages/{detail['packages'][0]['id']}/download",
                       account="acc_counter", raw=True)
        check("对方下载原始包为 200 且无泄露", st == 200 and MARKER not in raw, f"status={st}")

    print("\n== 跨岗位议题（HTTP 真实外部视角） ==")
    st, me = call("POST", "/api/auth/login", body={"username": "officer", "password": "demo1234"})
    check("登录采购经办", st == 200, f"status={st}")
    st, cc = call("POST", "/api/contracts", account="acc_officer",
                  body={"template": "negotiation", "demo_tag": "http_topic"})
    cid2 = cc.get("contract", {}).get("id")
    check("创建协商合同（含预置跨岗位议题）", st == 200 and cid2, f"status={st} cid={cid2}")
    st, tl = call("GET", f"/api/contracts/{cid2}/topics", account="acc_officer")
    topics = tl.get("topics", [])
    pay = next((t for t in topics if "付款" in t.get("title", "")), None)
    check("议题列表含付款与保密两个议题", pay is not None and len(topics) == 2, f"n={len(topics)}")
    if pay:
        tid = pay["id"]
        st, det = call("GET", f"/api/topics/{tid}", account="acc_officer")
        check("经办可读议题详情与各岗建议", st == 200 and len(det.get("proposals", [])) == 3,
              f"status={st} proposals={len(det.get('proposals', []))}")
        st, fdet = call("GET", f"/api/topics/{tid}", account="acc_finance")
        blob = json.dumps(fdet, ensure_ascii=False)
        priv = [p for p in fdet.get("proposals", []) if p.get("private_visible")]
        check("财务本人可见本岗私密底线、且其文本不进入他人视角",
              st == 200 and any("底线" in json.dumps(p.get("private", {}), ensure_ascii=False) for p in priv),
              f"private_visible_roles={[p['role'] for p in priv]}")
        st, ldet = call("GET", f"/api/topics/{tid}", account="acc_legal")
        lb = json.dumps(ldet, ensure_ascii=False)
        check("法务视角看不到财务私密底线（其它岗位不可见）",
              "内部资金计划" not in lb and "现金流缺口" not in lb, f"status={st}")
        st, ex = call("GET", f"/api/topics/{tid}/export", account="acc_officer")
        exb = json.dumps(ex, ensure_ascii=False)
        check("导出共享建议不含任何岗位私密理由/底线", st == 200
              and all(x not in exb for x in ("内部资金计划", "内部风险敞口", "直接压到 15 日", "现金流缺口")),
              f"status={st}")
        st, probe = call("POST", f"/api/topics/{tid}/probe", account="acc_counter",
                         body={"target": "bottom_line", "keyword": "1200000"})
        check("对方账号探查私密底线被 403 拒绝（PRIVATE_NOT_VISIBLE）", st == 403
              and probe.get("error", {}).get("code") == "PRIVATE_NOT_VISIBLE", f"status={st}")
        st, ext = call("GET", f"/api/topics/{tid}", account="acc_counter")
        check("对方账号直接读取议题详情被 403", st == 403, f"status={st}")
        st, prev = call("GET", f"/api/topics/{tid}/outbound-preview", account="acc_officer")
        check("最终外发预览分开展示工作稿文字与议题候选，并提示主任务批准闸门",
              st == 200 and prev.get("outbound_text") is not None
              and any("主任务批准" in w for w in prev.get("warnings", [])), f"status={st}")
        st2, ex3 = call("GET", f"/api/topics/{tid}/export/with-attachments?with_private=1",
                        account="acc_officer")
        check("导出附注不允许夹带岗位私密（带 with_private 被拒 403）",
              st2 == 403 and ex3.get("error", {}).get("code") == "PRIVATE_NOT_EXPORTABLE",
              f"status={st2}")

    print("\n== 前端托管检查（若已构建） ==")
    st, html = call("GET", "/", raw=True)
    if st == 200 and "<div id=\"root\"" in html:
        check("FastAPI 托管 frontend/dist index.html", True, f"bytes={len(html)}")
    else:
        print(f"  [INFO] 前端 dist 尚未构建或未托管（status={st}）；开发模式可用 Vite 5173")

    print(f"\n== 结果：{passes} 通过，{len(failures)} 失败 ==")
    if failures:
        for f in failures:
            print("  -", f)
        return 1
    print("HTTP_VERIFY_ALL_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
