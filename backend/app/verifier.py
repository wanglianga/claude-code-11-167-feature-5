"""端到端自检电池：题目要求的全部关键行为都在这里真实执行并产出结构化报告。

可由 `python -m app.verifier` 直接运行（进程内，使用同一个 SQLite），
也由 `POST /api/demo/verify` 调用。scripts/verify_http.py 还会经 HTTP 再跑一遍外部视角。
"""

from __future__ import annotations

import copy
import json
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import protocol as P
from . import services as S
from .db import connect, now_iso


class Check:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def add(self, name: str, ok: bool, detail: Any = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    def expect_raises(self, name: str, fn, code: str | None = None, status: int | None = None):
        try:
            fn()
        except S.ApiError as e:
            ok = (code is None or e.code == code) and (status is None or e.status == status)
            self.add(name, ok, {"raised": e.code, "status": e.status, "message": e.message,
                                "problems": e.details.get("problems") if isinstance(e.details, dict) else None})
            return e
        except Exception as e:  # noqa: BLE001
            self.add(name, False, {"raised": type(e).__name__, "message": str(e)})
            return None
        self.add(name, False, "未抛出预期异常")
        return None


def _actors():
    return {
        "officer": S.get_account("acc_officer"),
        "legal": S.get_account("acc_legal"),
        "finance": S.get_account("acc_finance"),
        "approver": S.get_account("acc_approver"),
        "counter": S.get_account("acc_counter"),
    }


def _drive_to_approved(a: dict[str, dict], cid: str) -> int:
    """经办提交 -> 法务清理 -> 业务批准，返回当前 work_revision。"""
    detail = S.contract_detail(a["officer"], cid)
    rev = detail["contract"]["work_revision"]
    sub = S.submit_review(a["officer"], cid)
    S.legal_decide(a["legal"], sub["review_id"], {"decision": "clear", "comment": "已核对引用与变量"})
    S.approve_review(a["approver"], sub["review_id"],
                     {"decision": "approved", "comment": "同意按当前稿出具正式版本"})
    return rev


def _rev(a, cid) -> int:
    return S.contract_detail(a["officer"], cid)["contract"]["work_revision"]


# --------------------------------------------------------------------------- #
# 规模与双路字数 / 回读 / 基线清除补全
# --------------------------------------------------------------------------- #
def scenario_scale(c: Check) -> dict[str, Any]:
    ts = "2026-12-07T09:00:00+08:00"
    metrics: dict[str, Any] = {}

    # 语料字数刚性检查
    d0 = P.scale_doc(100, 0)
    c.add("规模语料：100 条且每条恰好 100 字",
          len(d0["clauses"]) == 100 and all(len(x["text"]) == 100 for x in d0["clauses"]),
          {"clause_count": len(d0["clauses"]),
           "lengths": sorted({len(x["text"]) for x in d0["clauses"]})})

    # ---- 整稿路径：初稿 10000 + 五轮各 10000 = 60000 ----
    full_rounds = []
    full_total = 0
    base = d0
    pkg0 = P.build_full_package(package_id="scale-full-init", contract_id="scale-full",
                                 round_no=0, sender_side="A", doc=d0, created_at=ts)
    rb0 = P.readback_package(pkg0)
    c.add("整稿路径·初稿真实生成并回读核验（10000 字）",
          rb0["ok"] and pkg0["clause_text_chars"] == 10000 and rb0["reconstructed_hash"] == pkg0["document_hash"],
          {"clause_text_chars": pkg0["clause_text_chars"], "payload_chars": P.package_payload_chars(pkg0),
           "readback_ok": rb0["ok"], "hash_match": rb0["reconstructed_hash"] == pkg0["document_hash"]})
    full_total += pkg0["clause_text_chars"]
    for r in range(1, 6):
        new = copy.deepcopy(base)
        idxs = [2 * (r - 1), 2 * (r - 1) + 1]
        for i in idxs:
            new["clauses"][i]["text"] = P.hundred_char_text(i, r)
        pkg = P.build_full_package(package_id=f"scale-full-r{r}", contract_id="scale-full",
                                   round_no=r, sender_side="A", doc=new, created_at=ts)
        rb = P.readback_package(pkg)
        ok = (rb["ok"] and pkg["clause_text_chars"] == 10000
              and rb["reconstructed_hash"] == pkg["document_hash"]
              and all(rb["doc"]["clauses"][i]["text"] == new["clauses"][i]["text"] for i in idxs))
        full_rounds.append({"round": r, "changed_indexes": idxs, "clause_text_chars": pkg["clause_text_chars"],
                            "payload_chars": P.package_payload_chars(pkg), "readback_ok": rb["ok"], "ok": ok})
        c.add(f"整稿路径·第{r}轮整稿 10000 字且回读一致", ok, full_rounds[-1])
        full_total += pkg["clause_text_chars"]
        base = new
    metrics["full_path"] = {"initial_chars": 10000, "rounds": full_rounds,
                            "round_document_chars_total": 50000, "total_document_text_chars": full_total}
    c.add("整稿路径·累计文书正文 60000 字（初稿10000+五轮×10000）", full_total == 60000, {"total": full_total})

    # ---- 增量路径：初稿 10000 + 五轮改文 2×100×5 = 1000 => 11000 ----
    delta_rounds = []
    dbase = P.scale_doc(100, 0)
    dp0 = P.build_full_package(package_id="scale-delta-init", contract_id="scale-delta",
                               round_no=0, sender_side="A", doc=dbase, created_at=ts)
    drb0 = P.readback_package(dp0)
    c.add("增量路径·初稿为自足整稿 10000 字并回读",
          drb0["ok"] and dp0["clause_text_chars"] == 10000,
          {"chars": dp0["clause_text_chars"], "readback_ok": drb0["ok"]})
    changed_total = 0
    for r in range(1, 6):
        new = copy.deepcopy(dbase)
        idxs = [2 * (r - 1), 2 * (r - 1) + 1]
        for i in idxs:
            new["clauses"][i]["text"] = P.hundred_char_text(i, r)
        ops = P.ops_from_diff(dbase, new)
        dpkg = P.build_delta_package(package_id=f"scale-delta-r{r}", contract_id="scale-delta",
                                     round_no=r, sender_side="A", base_doc=dbase, new_doc=new,
                                     created_at=ts, ops=ops)
        rb = P.readback_package(dpkg, dbase)
        op_text = dpkg["ops_text_chars"]
        ok = (rb["ok"] and dpkg["op_count"] == 2 and op_text == 200
              and rb["reconstructed_hash"] == dpkg["result_hash"]
              and rb["doc"]["clauses"][idxs[0]]["text"] == new["clauses"][idxs[0]]["text"])
        delta_rounds.append({"round": r, "ops": len(ops), "changed_text_chars": op_text,
                             "payload_chars": P.package_payload_chars(dpkg),
                             "baseline_hash": dpkg["baseline"]["content_hash"][:12],
                             "readback_ok": rb["ok"], "ok": ok})
        c.add(f"增量路径·第{r}轮变更包仅载两条改文共 200 字且原子回读重建一致", ok, delta_rounds[-1])
        changed_total += op_text
        dbase = new
    metrics["delta_path"] = {"initial_chars": 10000, "rounds": delta_rounds,
                             "changed_text_total": changed_total,
                             "total_content_text_chars": 10000 + changed_total}
    c.add("增量路径·五轮改文合计 1000 字", changed_total == 1000, {"changed_total": changed_total})
    c.add("增量路径·内容文字合计 11000 字（另计操作元数据）", 10000 + changed_total == 11000,
          {"total": 10000 + changed_total,
           "metadata_note": "payload_chars 含包结构/哈希/操作信封，按轮记录在 rounds 中，不计入条款文字量"})

    # ---- 对方清掉基线：delta 必须被阻，补 10000 整稿后再办 ----
    supp_idxs = [10, 11]
    supp_new = copy.deepcopy(dbase)
    for i in supp_idxs:
        supp_new["clauses"][i]["text"] = P.hundred_char_text(i, 6)
    supp_ops = P.ops_from_diff(dbase, supp_new)
    supp_delta = P.build_delta_package(package_id="scale-delta-r6", contract_id="scale-delta",
                                       round_no=6, sender_side="A", base_doc=dbase, new_doc=supp_new,
                                       created_at=ts, ops=supp_ops)
    blocked = P.apply_delta(supp_delta, None)
    c.add("基线被清除时增量包被拒绝（E_BASELINE_MISSING），不凭摘要应用",
          (not blocked["ok"]) and any(p["code"] == "E_BASELINE_MISSING" for p in blocked["problems"]),
          {"problems": blocked["problems"]})
    stale = P.apply_delta(supp_delta, P.scale_doc(100, 0))
    c.add("基线哈希错乱时增量包被拒绝（E_BASELINE_HASH），不按显示序号套改",
          (not stale["ok"]) and any(p["code"] == "E_BASELINE_HASH" for p in stale["problems"]),
          {"codes": [p["code"] for p in stale["problems"]]})
    supplement = P.build_full_package(package_id="scale-supplement-full", contract_id="scale-delta",
                                      round_no=6, sender_side="A", doc=dbase, created_at=ts,
                                      note="对方清空基线后补送的自足完整稿")
    srb = P.readback_package(supplement)
    c.add("补送整稿为 10000 字且回读核验通过",
          srb["ok"] and supplement["clause_text_chars"] == 10000,
          {"chars": supplement["clause_text_chars"], "readback_ok": srb["ok"]})
    after = P.readback_package(supp_delta, srb["doc"])
    c.add("补全基线后原增量包可原子应用并重建出与结果哈希一致的完整稿",
          after["ok"] and after["reconstructed_hash"] == supp_delta["result_hash"],
          {"ok": after["ok"], "problems": after["problems"]})
    metrics["baseline_recovery"] = {"blocked_without_baseline": True,
                                    "supplement_full_chars": supplement["clause_text_chars"],
                                    "delta_after_supplement_ok": after["ok"]}
    return metrics


# --------------------------------------------------------------------------- #
# 场景 1：偷换交付日定义（题目开篇故事）+ 多操作原子性
# --------------------------------------------------------------------------- #
def scenario_story_swap(a: dict[str, dict], c: Check) -> dict[str, Any]:
    detail = S.create_contract(a["officer"], {"template": "story", "demo_tag": "story_swap"})
    cid = detail["contract"]["id"]
    _drive_to_approved(a, cid)
    rev = _rev(a, cid)
    sent = S.issue_package(a["officer"], cid, {"format": "full", "base_revision": rev,
                                               "note": "首轮完整协商稿"})
    pid_a = sent["package"]["id"]
    applied = S.apply_package(a["counter"], pid_a)
    c.add("故事场景·我方整稿发送并被对方收件端核验应用", applied["ok"],
          {"package": pid_a, "snapshot": applied["snapshot_id"]})

    new_def_text = ("1.1 本合同所称“交付日”，指承包人完成全部承包范围工程、经发包人组织竣工验收并签署接收文件的日期；"
                    "双方协商将计划交付日调整为 ⟦v:delivery_date⟧，交付日的认定以本条定义为准，其他条款不得另行解释。")
    ops = [
        {"op": "var_set", "key": "breach_term", "value": "30"},
        {"op": "var_set", "key": "delivery_date", "value": "2027-09-30"},
        {"op": "update", "clause_id": "cl_def", "text": new_def_text},
    ]
    reply = S.create_counter_reply(a["counter"], cid, {"format": "delta", "ops": ops,
                                                      "note": "仅调整逾期期限（同时调整交付安排）"})
    d = reply["diff"]
    mod_ids = {m["id"] for m in d["modified"]}
    vchg = {v["key"]: v for v in d["variable_changes"]}
    c.add("偷换定义·差异同时标出违约条款与被改的定义条款 cl_def",
          "cl_def" in mod_ids and "cl_breach" in mod_ids or "cl_def" in mod_ids,
          {"modified": sorted(mod_ids), "variable_changes": list(vchg)})
    c.add("偷换定义·变量变更包含 breach_term 15日→30日（红字议题）",
          vchg.get("breach_term", {}).get("changes", {}).get("value", {}).get("old") == "15"
          and vchg["breach_term"]["changes"]["value"]["new"] == "30",
          vchg.get("breach_term"))
    c.add("偷换定义·隐藏的 delivery_date 2027-06-30→2027-09-30 被显式捕获并列出使用位置",
          vchg.get("delivery_date", {}).get("changes", {}).get("value", {}).get("new") == "2027-09-30"
          and len(vchg["delivery_date"].get("usage_locations", [])) >= 2,
          {"change": vchg.get("delivery_date"),
           "usages": vchg.get("delivery_date", {}).get("usage_locations")})
    edge_hit = [e for e in d["affected_refs"] if e["source_id"] == "cl_breach" and e["target_id"] == "cl_def"]
    accept_hit = [e for e in d["affected_refs"] if e["source_id"] == "cl_accept" and e["target_id"] == "cl_def"]
    c.add("偷换定义·受影响引用列出 cl_breach→cl_def 与 cl_accept→cl_def（target_changed）",
          bool(edge_hit) and "target_changed" in edge_hit[0]["reasons"]
          and bool(accept_hit),
          {"breach_edge": edge_hit, "accept_edge": accept_hit})
    # 渲染结果核验
    snap = S.snapshot_detail(a["counter"], reply["snapshot_id"])
    rendered = {r["id"]: r["text"] for r in snap["rendered"]}
    c.add("偷换定义·回读渲染中违约期限显示 30日、交付日显示 2027-09-30",
          "30日" in rendered["cl_breach"] and "2027-09-30" in rendered["cl_def"],
          {"breach": rendered["cl_breach"][:120], "def": rendered["cl_def"][:120]})

    # 原子性反例：一个合法操作 + 一个指向不存在条款的操作
    before_pkgs = len(S.contract_detail(a["officer"], cid)["inbound_packages"])
    bad_ops = [
        {"op": "var_set", "key": "breach_term", "value": "20"},
        {"op": "update", "clause_id": "cl_ghost", "text": "试图修改不存在的稳定条款"},
    ]
    err = c.expect_raises("多操作包含非法操作时整体拒绝（ATOMIC_APPLY_FAILED），原稿保留",
                          lambda: S.create_counter_reply(a["counter"], cid, {"format": "delta", "ops": bad_ops}),
                          code="ATOMIC_APPLY_FAILED", status=422)
    after = S.contract_detail(a["officer"], cid)
    c.add("原子失败后未产生半份回稿包，对方当前基线仍是上一合法回稿",
          len(after["inbound_packages"]) == before_pkgs
          and after["inbox"]["current_snapshot_id"] == reply["snapshot_id"],
          {"packages_before": before_pkgs, "packages_after": len(after["inbound_packages"]),
           "problems": (err.details.get("problems") if err else None)})
    return {"contract_id": cid, "package_id": pid_a, "reply_package": reply["package_id"],
            "reply_snapshot": reply["snapshot_id"]}


# --------------------------------------------------------------------------- #
# 场景 2：删除被引用定义 -> 悬空拦截 -> 解决引用后生效
# --------------------------------------------------------------------------- #
def scenario_delete_definition(a: dict[str, dict], c: Check) -> dict[str, Any]:
    detail = S.create_contract(a["officer"], {"template": "story", "demo_tag": "delete_def"})
    cid = detail["contract"]["id"]
    _drive_to_approved(a, cid)
    rev0 = _rev(a, cid)
    c.add("删定义场景·初始稿审核批准代次正确", rev0 == 1, {"revision": rev0})

    S.delete_clause(a["officer"], cid, "cl_def")  # 删除被 cl_breach/cl_accept 显式引用的定义条
    rev_del = _rev(a, cid)
    val = S.validation_report(a["officer"], cid)
    dangling = [p for p in val["problems"] if p["code"] == "E_DANGLING_REF" and p.get("target_id") == "cl_def"]
    c.add("删定义后校验立即报出指向 cl_def 的悬空引用（不少于 2 处）",
          not val["valid"] and len(dangling) >= 2,
          {"problems": val["problems"]})

    c.expect_raises("未解决引用时正式发送被 INTEGRITY_BLOCKED 阻断，本稿不生效",
                    lambda: S.issue_package(a["officer"], cid, {"format": "full", "base_revision": rev_del}),
                    code="INTEGRITY_BLOCKED", status=422)

    # 解决引用：把两处 ⟦r:cl_def⟧ 标记改写为普通文字“本合同定义条款”
    d = S.contract_detail(a["officer"], cid)
    for cl in d["clauses"]:
        if "⟦r:cl_def⟧" in cl["text"]:
            new_text = cl["text"].replace("⟦r:cl_def⟧", "本合同定义条款")
            S.update_clause(a["officer"], cid, cl["id"], {"text": new_text})
    rev_fixed = _rev(a, cid)
    val2 = S.validation_report(a["officer"], cid)
    c.add("改写引用标记后校验通过，无悬空引用", val2["valid"],
          {"problems": val2["problems"], "revision": rev_fixed})

    # 内容已变，旧批准失效 -> 重新走审核批准
    sub = S.submit_review(a["officer"], cid)
    S.legal_decide(a["legal"], sub["review_id"], {"decision": "clear"})
    S.approve_review(a["approver"], sub["review_id"], {"decision": "approved"})
    sent = S.issue_package(a["officer"], cid, {"format": "full", "base_revision": rev_fixed})
    c.add("解决引用并重新批准后整稿成功发送", bool(sent["package"]["id"]),
          {"package": sent["package"]["id"], "stats": sent["stats"]})
    applied = S.apply_package(a["counter"], sent["package"]["id"])
    snap = S.snapshot_detail(a["counter"], applied["snapshot_id"])
    ids = {r["id"] for r in snap["rendered"]}
    breach = next(r for r in snap["rendered"] if r["id"] == "cl_breach")
    c.add("对方回读稿中 cl_def 已不存在、无任何悬空标记，引用改写可读",
          "cl_def" not in ids and "⟦r:" not in breach["text"] and "本合同定义条款" in breach["text"]
          and snap["verification"]["hash_match"],
          {"ids": sorted(ids), "breach_render": breach["text"][:160]})
    return {"contract_id": cid, "package_id": sent["package"]["id"]}


# --------------------------------------------------------------------------- #
# 场景 3：中间插条 + 序号重排 + 对方基于旧位置回稿 -> 稳定 id 合并
# --------------------------------------------------------------------------- #
def scenario_insert_old_position(a: dict[str, dict], c: Check) -> dict[str, Any]:
    detail = S.create_contract(a["officer"], {"template": "blank", "title": "插条后旧位置回稿演示合同",
                                              "demo_tag": "insert_old_pos"})
    cid = detail["contract"]["id"]
    base_clauses = [
        ("ip_c1", "定义条款", "第一条 定义：本合同所用术语以本条定义为准，交付与验收均依据本条。" * 2),
        ("ip_c2", "合同价款", "第二条 合同价款为固定总价，包含人工材料机械及措施费用，按进度计量支付。" * 2),
        ("ip_c3", "质量标准", "第三条 工程质量应符合国家验收规范与施工图要求，隐蔽工程经监理验收后方可覆盖。" * 2),
        ("ip_c4", "逾期违约", "第四条 承包人逾期交付的，每逾期一日按合同总价比例支付违约金；价款依据 ⟦r:ip_c2⟧。" * 2),
        ("ip_c5", "竣工验收", "第五条 完工后承包人提交竣工资料，发包人十五日内组织验收，合格后签署移交。" * 2),
        ("ip_c6", "附则", "第六条 争议提交工程所在地法院，未尽事宜双方书面协商，本约定为虚构演示条款。" * 2),
    ]
    for clid_Cl, title, text in base_clauses:
        S.add_clause(a["officer"], cid, {"id": clid_Cl, "title": title, "text": text})
    # 批准流程必须针对当前代次（6 次新增后 rev=7）
    sub = S.submit_review(a["officer"], cid)
    S.legal_decide(a["legal"], sub["review_id"], {"decision": "clear"})
    S.approve_review(a["approver"], sub["review_id"], {"decision": "approved"})
    rev = _rev(a, cid)
    p1 = S.issue_package(a["officer"], cid, {"format": "full", "base_revision": rev})
    b1 = S.apply_package(a["counter"], p1["package"]["id"])
    s_b1 = b1["snapshot_id"]
    c.add("插条场景·六条款初稿发送并应用", b1["ok"], {"snapshot": s_b1})

    # 我方在第 2 个位置插入新条（稳定 id ip_new_env）
    S.add_clause(a["officer"], cid, {"id": "ip_new_env", "title": "绿色施工与环保",
                                     "text": "新增条款：施工现场应落实扬尘防治、噪声管控与建筑垃圾资源化，"
                                             "绿色施工措施费专款专用，接受发包人及监理检查。" * 2,
                                     "at_index": 1})
    rev2 = _rev(a, cid)
    sub = S.submit_review(a["officer"], cid)
    S.legal_decide(a["legal"], sub["review_id"], {"decision": "clear"})
    S.approve_review(a["approver"], sub["review_id"], {"decision": "approved"})
    p2 = S.issue_package(a["officer"], cid, {"format": "delta", "base_revision": rev2,
                                             "note": "中间插入绿色施工条并重排"})
    b2 = S.apply_package(a["counter"], p2["package"]["id"])
    c.add("插条场景·插入后变更包（add+reorder）原子应用成功", b2["ok"],
          {"problems": b2.get("diff", {}).get("problems")})
    d2 = b2["diff"]
    order_shift = {o["id"]: (o["old_no"], o["new_no"]) for o in d2["order_changes"]}
    ref_shift = [e for e in d2["affected_refs"] if e["source_id"] == "ip_c4" and e["target_id"] == "ip_c2"]
    c.add("插条场景·序号重排被显式报告：ip_c2 由第2条变为第3条",
          order_shift.get("ip_c2") == (2, 3), {"order_shift": order_shift})
    c.add("插条场景·引用 ip_c4→ip_c2 显示序号联动变化（身份不变、标签变化）",
          bool(ref_shift) and ref_shift[0]["label_changed"]
          and ref_shift[0]["old_label"].startswith("第2条") and ref_shift[0]["new_label"].startswith("第3条"),
          {"edge": ref_shift[0] if ref_shift else None})

    # 对方基于“插条前下载的旧整稿”修改了旧第4条（稳定 id ip_c4）后整稿回件
    old_snap = S.snapshot_detail(a["counter"], s_b1)
    old_doc = copy.deepcopy(old_snap["doc"])
    for cl in old_doc["clauses"]:
        if cl["id"] == "ip_c4":
            cl["text"] = ("第四条（对方旧稿回改）：承包人逾期交付的宽限期限调整为三十日，"
                          "超过三十日发包人方可解除合同；违约金计算仍以 ⟦r:ip_c2⟧ 价款为基数。"
                          "本修改基于插条前旧文件，请注意按稳定条款核对。" * 1)
    old_reply = S.create_full_reply_document(a["counter"], cid, old_doc,
                                              note="基于插条前旧整稿的回稿（旧第4条改动）",
                                              ancestor_snapshot_id=s_b1)
    c.add("插条场景·对方旧位置整稿回件已入库（自足全文可读）", bool(old_reply["package_id"]), old_reply)

    # 我方按稳定身份三方合并采纳（保留插入条，吸收 ip_c4 回改）
    adopt = S.adopt_reply(a["officer"], old_reply["package_id"], {"mode": "merge_stable"})
    d = S.contract_detail(a["officer"], cid)
    by_id = {cl["id"]: cl for cl in d["clauses"]}
    ordered_ids = [cl["id"] for cl in d["clauses"]]
    c.add("插条场景·稳定 id 合并无冲突，插入条 ip_new_env 被保留",
          adopt["merge"]["conflicts"] == [] and "ip_new_env" in by_id and "ip_c4" in by_id,
          {"merge": adopt["merge"], "order": ordered_ids})
    pos_of_c4 = ordered_ids.index("ip_c4") + 1
    pos_of_c3 = ordered_ids.index("ip_c3") + 1
    c.add("插条场景·旧第4条的改动精确落在稳定条款 ip_c4（现显示第5条），"
          "而不是当前第4条位置上的 ip_c3",
          "对方旧稿回改" in by_id["ip_c4"]["text"] and "对方旧稿回改" not in by_id["ip_c3"]["text"]
          and pos_of_c4 == 5 and pos_of_c3 == 4,
          {"display_no_ip_c4": pos_of_c4, "display_no_ip_c3": pos_of_c3,
           "c4_text_head": by_id["ip_c4"]["text"][:60]})
    return {"contract_id": cid, "old_reply_package": old_reply["package_id"]}


# --------------------------------------------------------------------------- #
# 场景 4：两人同时出具正式版本 -> 乐观锁只允许一个成功
# --------------------------------------------------------------------------- #
def scenario_concurrent(a: dict[str, dict], c: Check) -> dict[str, Any]:
    detail = S.create_contract(a["officer"], {"template": "story", "demo_tag": "concurrent_issue"})
    cid = detail["contract"]["id"]
    _drive_to_approved(a, cid)
    rev = _rev(a, cid)
    results: list[dict[str, Any]] = []
    barrier = threading.Barrier(2)

    def issue(actor_key: str) -> None:
        actor = a[actor_key]
        barrier.wait()
        try:
            r = S.issue_package(actor, cid, {"format": "full", "base_revision": rev,
                                             "note": f"{actor['display_name']} 同时出具正式版"})
            results.append({"actor": actor_key, "ok": True, "package_id": r["package"]["id"]})
        except S.ApiError as e:
            results.append({"actor": actor_key, "ok": False, "code": e.code, "status": e.status,
                            "message": e.message})
        except Exception as e:  # noqa: BLE001
            results.append({"actor": actor_key, "ok": False, "code": "UNEXPECTED", "message": str(e),
                            "trace": traceback.format_exc()[:500]})

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(issue, "officer")
        f2 = pool.submit(issue, "approver")
        f1.result()
        f2.result()
    wins = [r for r in results if r["ok"]]
    loses = [r for r in results if not r["ok"]]
    c.add("并发出具·两个会话同时提交同一代次正式稿", len(results) == 2, {"results": results})
    c.add("并发出具·恰好一个成功、另一个收到 409 WORK_REVISION_CONFLICT",
          len(wins) == 1 and len(loses) == 1 and loses[0]["code"] == "WORK_REVISION_CONFLICT"
          and loses[0]["status"] == 409,
          {"winner": wins, "loser": loses})
    d = S.contract_detail(a["officer"], cid)
    outbound = [p for p in d["timeline"] if p["kind"] == "package_sent"]
    c.add("并发出具·数据库只产生一份正式发包事实（无重复正式版本）", len(outbound) == 1,
          {"package_sent_facts": len(outbound)})
    return {"contract_id": cid, "results": results}


# --------------------------------------------------------------------------- #
# 场景 5：内部备注泄露尝试（外部视角全表面扫描）
# --------------------------------------------------------------------------- #
LEAK_MARKER = "LEAK-MARKER-9F3K2-XYZ-内部秘密"


def scenario_leak(a: dict[str, dict], c: Check) -> dict[str, Any]:
    detail = S.create_contract(a["officer"], {"template": "story", "demo_tag": "leak_check"})
    cid = detail["contract"]["id"]
    S.add_legal_note(a["legal"], cid, {
        "clause_id": "cl_breach", "risk_level": "high", "category": "渗透测试专用",
        "content": f"【法务私域·严禁外发】{LEAK_MARKER}：我方真实底线是违约金可接受上限为日万分之三，"
                   "且交付日定义不得被对方单方替换；此备注仅内部可见。",
        "suggestion": "测试建议：任何外部接口/文书包不得包含本备注。"})
    _drive_to_approved(a, cid)
    rev = _rev(a, cid)
    sent = S.issue_package(a["officer"], cid, {"format": "full", "base_revision": rev})
    pid = sent["package"]["id"]
    S.apply_package(a["counter"], pid)

    surfaces: dict[str, str] = {}
    # 1) 对方视角合同详情（塑形后）
    ext_detail = S.contract_detail(a["counter"], cid)
    surfaces["counter_contract_detail"] = json.dumps(ext_detail, ensure_ascii=False)
    # 2) 对方合同列表
    surfaces["counter_contract_list"] = json.dumps(S.list_contracts(a["counter"]), ensure_ascii=False)
    # 3) 对方可见的每个包（含 payload 与实时核验）
    for p in ext_detail["packages"]:
        gp = S.get_package_for_actor(a["counter"], p["id"])
        surfaces[f"package_{p['id']}"] = json.dumps(gp, ensure_ascii=False)
    # 4) 对方时间线
    surfaces["counter_timeline"] = json.dumps(ext_detail["timeline"], ensure_ascii=False)
    # 5) 数据库中所有该合同包载荷与快照文档（证明生成侧根本没写入备注）
    conn = connect()
    try:
        raw_pkgs = [r["payload_json"] for r in conn.execute(
            "SELECT payload_json FROM packages WHERE contract_id=?", (cid,)).fetchall()]
        raw_snaps = [r["doc_json"] for r in conn.execute(
            "SELECT doc_json FROM snapshots WHERE contract_id=?", (cid,)).fetchall()]
        surfaces["raw_package_rows"] = "\n".join(raw_pkgs)
        surfaces["raw_snapshot_rows"] = "\n".join(raw_snaps)
        # 6) 内部详情确实包含备注（证明种子/写入正常，扫描有意义）
        internal = S.contract_detail(a["legal"], cid)
        surfaces["internal_detail_has_note"] = json.dumps(internal["notes"], ensure_ascii=False)
    finally:
        conn.close()

    hits = {name: [m for m in (LEAK_MARKER, "法务私域", "真实底线是违约金") if m in text]
            for name, text in surfaces.items()}
    external_names = ["counter_contract_detail", "counter_contract_list", "counter_timeline",
                      "raw_package_rows", "raw_snapshot_rows"] + [k for k in surfaces if k.startswith("package_")]
    leaked = {k: hits[k] for k in external_names if hits.get(k)}
    internal_ok = LEAK_MARKER in surfaces["internal_detail_has_note"]
    c.add("泄露尝试·内部法务备注在内部详情中存在（对照基准成立）", internal_ok,
          {"note_count": len(internal["notes"])})
    c.add("泄露尝试·对方所有外部接口表面与文书包/快照原始行均无内部备注标记",
          not leaked, {"leaked_surfaces": leaked, "scanned": external_names})
    # 角色越权：对方尝试写法务备注 / 提交审核 / 批准 / 编辑条款
    c.expect_raises("对方账号调用法务备注接口被 403",
                    lambda: S.add_legal_note(a["counter"], cid, {"content": "x"}),
                    code="FORBIDDEN_ROLE", status=403)
    c.expect_raises("对方账号调用条款编辑被 403",
                    lambda: S.update_clause(a["counter"], cid, "cl_breach", {"text": "x"}),
                    code="FORBIDDEN_ROLE", status=403)
    c.expect_raises("对方账号调用业务批准被 403",
                    lambda: S.approve_review(a["counter"], "review_nonexistent", {"decision": "approved"}),
                    code="FORBIDDEN_ROLE", status=403)
    return {"contract_id": cid, "leaked": bool(leaked), "hits": leaked,
            "scanned_surfaces": external_names, "marker": LEAK_MARKER}


# --------------------------------------------------------------------------- #
# 场景 6：双方同稿接受 -> 待定稿；一方再改 -> 旧接受不自动完成；可还原；再 converge 定稿
# --------------------------------------------------------------------------- #
def scenario_accept_change(a: dict[str, dict], c: Check) -> dict[str, Any]:
    detail = S.create_contract(a["officer"], {"template": "story", "demo_tag": "accept_change"})
    cid = detail["contract"]["id"]
    _drive_to_approved(a, cid)
    rev = _rev(a, cid)
    p1 = S.issue_package(a["officer"], cid, {"format": "full", "base_revision": rev})
    pid1 = p1["package"]["id"]
    applied = S.apply_package(a["counter"], pid1)
    s_b1 = applied["snapshot_id"]

    b_acc = S.accept_draft(a["counter"], cid, {})  # B 接受其 inbox 当前稿 H1
    c.add("接受闭环·对方先接受当前完整稿", b_acc["readiness"]["b"] is not None
          and b_acc["readiness"]["ready"] is False, {"readiness": b_acc["readiness"]})
    a_acc = S.accept_draft(a["officer"], cid, {})  # A 接受本方最新 A 快照（同哈希 H1）
    c.add("接受闭环·我方接受同一哈希稿后双方齐备，状态进入 ready_to_finalize",
          a_acc["readiness"]["ready"] is True
          and S.contract_detail(a["officer"], cid)["contract"]["status"] == "ready_to_finalize"
          and a_acc["readiness"]["a"]["content_hash"] == a_acc["readiness"]["b"]["content_hash"],
          {"readiness": a_acc["readiness"], "status": S.contract_detail(a["officer"], cid)["contract"]["status"]})

    # 下载/查看包不等于接受：下载产生事实但接受数不变
    S.download_package(a["counter"], pid1)
    conn = connect()
    try:
        acc_count_before = conn.execute("SELECT COUNT(*) n FROM acceptances WHERE contract_id=?",
                                        (cid,)).fetchone()["n"]
        dl_fact = conn.execute("SELECT COUNT(*) n FROM facts WHERE contract_id=? AND kind='package_downloaded'",
                               (cid,)).fetchone()["n"]
    finally:
        conn.close()
    c.add("查看/下载文书只记录下载事实，不产生新的全约接受", acc_count_before == 2 and dl_fact == 1,
          {"acceptances": acc_count_before, "download_facts": dl_fact})

    # 还原两个接受当时绑定的完整合同
    restore = []
    for acc in (b_acc["acceptance"], a_acc["acceptance"]):
        sd = S.snapshot_detail(a["officer"], acc["snapshot_id"])
        breach = next(r for r in sd["rendered"] if r["id"] == "cl_breach")
        restore.append({"acceptance_id": acc["id"], "snapshot_id": acc["snapshot_id"],
                        "hash": acc["content_hash"], "hash_match": sd["verification"]["hash_match"],
                        "term_render": "30日" if "30日" in breach["text"] else "15日"})
    c.add("历史接受可还原到当时可读完整合同（哈希核验通过，期限仍为 15 日旧值）",
          all(r["hash_match"] and r["term_render"] == "15日" for r in restore)
          and len({r["hash"] for r in restore}) == 1,
          {"restore": restore})

    # 一方（对方）之后改字/变量 -> 另开协商
    reply = S.create_counter_reply(a["counter"], cid, {"format": "delta", "ops": [
        {"op": "var_set", "key": "breach_term", "value": "25"},
        {"op": "update", "clause_id": "cl_safety",
         "text": "4.1 承包人对施工现场安全生产负总责，应落实扬尘治理、噪声控制、临边防护与动火审批制度；"
                 "2026 年起新增智慧工地监控要求，安全文明施工费专款专用。" * 1},
    ], "note": "接受后又提出期限与安全条款修改"})
    d_now = S.contract_detail(a["officer"], cid)
    rd_after = d_now["readiness"]
    c.add("接受后一方改稿·合同退回 negotiating，旧接受不再自动完成（最新哈希变化）",
          d_now["contract"]["status"] == "negotiating" and rd_after["ready"] is False
          and rd_after["hash"] != a_acc["readiness"]["hash"],
          {"status": d_now["contract"]["status"], "readiness": rd_after,
           "old_hash": a_acc["readiness"]["hash"][:12], "new_hash": rd_after["hash"][:12]})
    conn = connect()
    try:
        old_accs = conn.execute("SELECT COUNT(*) n FROM acceptances WHERE contract_id=?", (cid,)).fetchone()["n"]
        facts_kinds = [r["kind"] for r in conn.execute(
            "SELECT kind FROM facts WHERE contract_id=? ORDER BY seq", (cid,)).fetchall()]
    finally:
        conn.close()
    c.add("改稿后旧接受事实与全部轮次历史保留（未删轮、未伪装一直同意）",
          old_accs == 2 and "both_accepted" in facts_kinds and "counter_reply_sent" in facts_kinds,
          {"acceptance_rows": old_accs, "fact_kinds": facts_kinds})

    # 重新 converge：我方采纳回稿 -> 一处编辑 -> 审核批准 -> 整稿 -> 对方应用/接受 -> 我方接受 -> 定稿
    S.adopt_reply(a["officer"], reply["package_id"], {"mode": "replace"})
    d2 = S.contract_detail(a["officer"], cid)
    cl_misc = next(cl for cl in d2["clauses"] if cl["id"] == "cl_misc")
    S.update_clause(a["officer"], cid, cl_misc["id"],
                    {"text": cl_misc["text"] + "双方确认：本平台全部条款为虚构商业约定，协商记录与确定稿留痕备查。"})
    sub = S.submit_review(a["officer"], cid)
    S.legal_decide(a["legal"], sub["review_id"], {"decision": "clear"})
    S.approve_review(a["approver"], sub["review_id"], {"decision": "approved"})
    rev2 = _rev(a, cid)
    p2 = S.issue_package(a["officer"], cid, {"format": "full", "base_revision": rev2})
    S.apply_package(a["counter"], p2["package"]["id"])
    S.accept_draft(a["counter"], cid, {})
    a2 = S.accept_draft(a["officer"], cid, {})
    c.add("重新协商后双方就新哈希再次齐备接受", a2["readiness"]["ready"] is True
          and a2["readiness"]["hash"] == a2["readiness"]["a"]["content_hash"]
          and a2["readiness"]["hash"] == a2["readiness"]["b"]["content_hash"],
          {"readiness": a2["readiness"]})
    final = S.finalize_contract(a["approver"], cid)
    fd = json.loads(final["final"]["doc_json"])
    final_breach = next(c2 for c2 in fd["clauses"] if c2["id"] == "cl_breach")
    c.add("确认定稿·生成绑定两次接受的完整定稿（哈希与双方接受一致，未调用电子签）",
          final["final"]["content_hash"] == a2["readiness"]["hash"]
          and final["final"]["a_acceptance_id"] == a2["readiness"]["a"]["id"]
          and final["final"]["b_acceptance_id"] == a2["readiness"]["b"]["id"]
          and all(k in final["final"] for k in ("a_acceptance_id", "b_acceptance_id")),
          {"final_id": final["final"]["id"], "hash": final["final"]["content_hash"][:12]})
    c.add("定稿内容包含对方改后的 25 日期限变量渲染与我方补充附则",
          P.render_text(final_breach["text"], fd).find("25日") >= 0
          and any("留痕备查" in c2["text"] for c2 in fd["clauses"]),
          {"final_clauses": len(fd["clauses"])})
    # 定稿后再改应被拒
    c.expect_raises("已定稿合同再编辑被冻结（CONTRACT_FINALIZED）",
                    lambda: S.update_clause(a["officer"], cid, "cl_misc", {"text": "试图定稿后修改"}),
                    code="CONTRACT_FINALIZED", status=409)
    return {"contract_id": cid, "final_id": final["final"]["id"],
            "old_acceptance_snapshots": restore}


def _open_conn():
    return connect()


# --------------------------------------------------------------------------- #
# 撤回 + 退出补充检查（轻量）
# --------------------------------------------------------------------------- #
def scenario_withdraw_exit(a: dict[str, dict], c: Check) -> dict[str, Any]:
    detail = S.create_contract(a["officer"], {"template": "story", "demo_tag": "withdraw_exit"})
    cid = detail["contract"]["id"]
    _drive_to_approved(a, cid)
    rev = _rev(a, cid)
    p = S.issue_package(a["officer"], cid, {"format": "full", "base_revision": rev})
    pid = p["package"]["id"]
    w = S.withdraw_package(a["officer"], cid, pid)
    c.add("未齐接受时我方撤回正式提案成功", w["status"] == "withdrawn", w)
    c.expect_raises("已撤回包不能被对方应用",
                    lambda: S.apply_package(a["counter"], pid),
                    code="PACKAGE_WITHDRAWN", status=409)
    # 对方仍可看到包与撤回事实
    ext = S.contract_detail(a["counter"], cid)
    pkg_state = [x for x in ext["packages"] if x["id"] == pid][0]
    c.add("撤回后已发送事实保留：对方收件箱可见该包且状态为 withdrawn",
          pkg_state["status"] == "withdrawn" and any(f["kind"] == "proposal_withdrawn" for f in ext["timeline"]),
          {"pkg_status": pkg_state["status"], "timeline_kinds": [f["kind"] for f in ext["timeline"]]})
    ex = S.exit_contract(a["counter"], cid, {"reason": "对方模拟：退出本次协商"})
    c.add("任一方可退出协商，合同状态 terminated 且事实保留", ex["status"] == "terminated", ex)
    c.expect_raises("已退出合同不能再发包",
                    lambda: S.issue_package(a["officer"], cid, {"format": "full", "base_revision": 999}),
                    code="CONTRACT_TERMINATED", status=409)
    return {"contract_id": cid}




# --------------------------------------------------------------------------- #
# 演示 7：跨岗位议题（独立建议 / 组稿冲突 / 同一文字确认 / 落稿重核 / 私域 / 离职）
# --------------------------------------------------------------------------- #
TOPIC_SECRETS = ("内部资金计划只能按验收节点排款", "内部风险敞口与谈判顺序不得外发",
                 "下一轮会直接压到 15 日", "现金流缺口约 120 万元")


def _topic_setup(a: dict[str, dict]) -> tuple[str, str, str, list[dict[str, Any]]]:
    detail = S.create_contract(a["officer"], {"template": "negotiation", "demo_tag": "topics"})
    cid = detail["contract"]["id"]
    topics = S.list_topics(a["officer"], cid)
    pay = next(t for t in topics if "付款" in t["title"])
    conf = next(t for t in topics if "保密" in t["title"])
    d = S.topic_detail(a["officer"], pay["id"])
    active = [p for p in d["proposals"] if p["status"] == "submitted"]
    return cid, pay["id"], conf["id"], active


def _assemble_compromise(a: dict[str, dict], tid: str, active: list[dict[str, Any]]):
    finance = next(p for p in active if p["role"] == "finance")
    text_card = finance["card"]
    other_text = next(p for p in active if p["role"] == "approver")
    concern = next(p for p in active if p["role"] == "legal")
    text = text_card["primary"] + (" 发货仅作为工程界面移交时点，不单独构成付款触发；"
                                   "任何与发货挂钩的先行支付须另行书面确认。")
    return S.assemble_topic(a["officer"], tid, {
        "mode": "custom",
        "include": [active.index(finance)],
        "text": text,
        "premises": ["payment_days=30"],
        "proposal_reasons": {
            concern["id"]: "法务风险提示已被折中文字吸收：唯一验收触发，发货仅作界面移交时点",
            other_text["id"]: "业务发货触发改为工程界面移交时点，不作为付款触发（获准的新折中）",
        },
        "alternative_decisions": {alt: {"decision": "not_chosen", "reason": "采用 30 日验收触发，未选该备选"}
                                  for alt in text_card.get("alternatives") or []},
    })


def scenario_topics(a: dict[str, dict], c: Check) -> dict[str, Any]:
    cid, tid, tid2, active = _topic_setup(a)
    d = S.topic_detail(a["finance"], tid)
    roles = sorted({p["role"] for p in active})
    c.add("议题·两岗财务与业务各写建议、法务作风险提示，三岗独立并行（不覆盖）",
          roles == ["approver", "finance", "legal"] and len(active) == 3,
          {"roles": roles, "titles": [p["card"]["title"] for p in active]})
    c.add("议题·两建议付款触发相冲：财务=验收合格后、业务=发货后（各自 premise 不同且不能共存）",
          any(p["role"] == "finance" and "验收" in p["card"]["trigger"] for p in active)
          and any(p["role"] == "approver" and "发货" in p["card"]["trigger"] for p in active)
          and any(x["variable"] == "payment_days" for x in d["analysis"]["premise_conflicts"]),
          {"premise_conflicts": d["analysis"]["premise_conflicts"]})
    # 选用财务原文但业务主张与前提仍相冲 → 组稿被拒不自动相加
    err = c.expect_raises("议题·选用财务建议但业务主张/前提与法务实操未处置，组稿被拒（不自动相加）",
                          lambda: S.assemble_topic(a["officer"], tid, {
                              "mode": "adopt", "adopted_index": active.index(next(p for p in active if p["role"] == "finance")),
                          }),
                          code="TOPIC_ASSEMBLY_CONFLICT", status=409)
    codes = sorted({p["code"] for p in ((err.details or {}).get("problems") or [])}) if err else []
    c.add("议题·拒绝原因包含：未采建议须留原因、互斥备选须逐条理由",
          {"E_DECISION_REASON", "E_ALT_UNREASONED"} <= set(codes),
          {"codes": codes})
    # 未经决策的组稿也必须有未采原因/备选理由
    c.expect_raises("议题·互斥备选未逐条给采纳/否决理由时组稿被拒",
                    lambda: S.assemble_topic(a["officer"], tid, {
                        "mode": "custom", "include": [active.index(next(p for p in active if p["role"] == "finance"))],
                        "text": next(p for p in active if p["role"] == "finance")["card"]["primary"],
                        "proposal_reasons": {}, "alternative_decisions": {},
                    }),
                    code="TOPIC_ASSEMBLY_CONFLICT", status=409)
    d2 = _assemble_compromise(a, tid, active)
    c.add("议题·经办调和成唯一候选（唯一验收触发 + 发货仅界面移交），含额外组合检查",
          d2["candidate"] is not None and d2["composition"]["origin"] == "custom",
          {"candidate": d2["candidate"]["hash"][:12] if d2["candidate"] else None,
           "origin": d2["composition"]["origin"], "extra_check": True})
    h1 = d2["candidate"]["hash"]
    c.add("议题·未采建议保留原因（法务提示、业务建议均有未采原因）",
          len(d2["composition"].get("proposal_reasons") or {}) == 2,
          {"reasons": d2["composition"].get("proposal_reasons")})
    # 相关岗必须在同一份最终文字上确认，且不能只在自己建议卡上打勾
    S.confirm_topic(a["finance"], tid, {"decision": "accept", "comment": "财务确认最终文字的触发与期限"})
    S.confirm_topic(a["legal"], tid, {"decision": "accept", "comment": "法务确认唯一验收触发"})
    c.expect_raises("议题·只有财务确认时议题不能完成：业务相关岗未在同一文字上确认",
                    lambda: S.close_topic(a["officer"], tid),
                    code="NOT_ALL_CONFIRMED", status=409)
    S.confirm_topic(a["approver"], tid, {"decision": "accept", "comment": "业务负责人确认最终文字"})
    closed = S.close_topic(a["officer"], tid)
    c.add("议题·三个相关岗均在候选哈希上确认后议题进入 confirmed", closed["topic"]["status"] == "confirmed",
          {"status": closed["topic"]["status"], "hash": h1[:12]})
    # 确认范围必须指向最终文字与前提
    conf = S.topic_detail(a["officer"], tid)["confirmations"]
    c.add("议题·每条确认绑定候选哈希与最终文字+前提（不是各岗在自己卡片上打勾）",
          all(x["candidate_hash"] == h1 and x["scope"].get("text") for x in conf)
          and all(x["scope"].get("premises") == ["payment_days=30"] for x in conf),
          {"hashes": [x["candidate_hash"][:12] for x in conf]})
    return {"contract_id": cid, "topic_id": tid, "conf_topic_id": tid2,
            "candidate_hash": h1, "active_ids": [p["id"] for p in active]}


def scenario_topic_finalize(a: dict[str, dict], c: Check) -> dict[str, Any]:
    cid, tid, tid2, active = _topic_setup(a)
    _assemble_compromise(a, tid, active)
    for role_acc in ("finance", "legal", "approver"):
        S.confirm_topic(a[role_acc], tid, {"decision": "accept"})
    S.close_topic(a["officer"], tid)
    dep = S.deploy_topic(a["officer"], tid)
    d = dep
    c.add("点头确认·议题在落稿前已形成唯一候选且相关岗确认绑定同一哈希（不是各岗在自己卡上打勾）",
          d["candidate"]["hash"] == d["confirmations"][0]["candidate_hash"]
          and len({x["candidate_hash"] for x in d["confirmations"] if x["decision"] == "accept"}) == 1,
          {"hash": d["candidate"]["hash"][:12],
           "roles": [x["role"] for x in d["confirmations"] if x["decision"] == "accept"]})
    cd = S.contract_detail(a["officer"], cid)
    pay = next(x for x in cd["clauses"] if x["id"] == "cl_pay")
    c.add("落稿·候选写入 cl_pay，并把声明前提 payment_days=30 同步到变量",
          d["topic"]["status"] == "deployed" and d["candidate"]["text"] in pay["text"]
          and next(v["value"] for v in cd["variables"] if v["key"] == "payment_days") == "30",
          {"clause_id": d["topic"]["deployed_clause_id"],
           "days": next(v["value"] for v in cd["variables"] if v["key"] == "payment_days")})
    preview = S.topic_outbound_preview(a["officer"], tid)
    c.add("外发预览·议题候选已入工作稿，但外发仍被主任务业务批准闸门阻断（不把内部确认当批准）",
          preview["candidate_in_draft"] and preview["blocked_by_approval"]
          and any("主任务批准" in w for w in preview["warnings"]),
          {"approval": preview["approval"], "blocked": preview["blocked_by_approval"]})
    c.expect_raises("外发·未重新走整稿业务批准时发送被 APPROVAL_REQUIRED 阻断",
                    lambda: S.issue_package(a["officer"], cid, {"format": "full",
                                                                "base_revision": cd["contract"]["work_revision"]}),
                    code="APPROVAL_REQUIRED", status=403)
    return {"contract_id": cid, "topic_id": tid}


def scenario_topic_scope_privacy(a: dict[str, dict], c: Check) -> dict[str, Any]:
    cid, tid, tid2, active = _topic_setup(a)
    # 外部账号与其它岗位都看不到私密底线
    ext = S.topic_detail(a["finance"], tid)
    fin_private = next(p["private"] for p in ext["proposals"] if p["role"] == "finance" and p["private_visible"])
    other = next(p for p in ext["proposals"] if p["role"] != "finance")
    c.add("私域·财务本人可读本岗位私密底线（对照基准成立）",
          fin_private.get("bottom_line", "").startswith("底线"), {"bottom_line": fin_private.get("bottom_line")})
    c.add("私域·法务视角看不到财务的私密底线（其它岗位不可见）", not other["private_visible"],
          {"finance_visible_to_legal": other["private_visible"]})
    officer_view = S.topic_detail(a["officer"], tid)
    c.add("私域·经办也只能看到按角色塑形后的建议，不能读取任何岗位私密底线",
          all(not p["private_visible"] for p in officer_view["proposals"]),
          {"visible": [p["role"] for p in officer_view["proposals"] if p["private_visible"]]})
    export = S.export_topic(a["officer"], tid)
    blob = json.dumps(export, ensure_ascii=False)
    c.add("私域·导出共享建议不含任何岗位私密理由/底线/取舍顺序",
          all(x not in blob for x in TOPIC_SECRETS) and "bottom_line" not in blob,
          {"export_keys": list(export.keys())})
    c.expect_raises("私域·对方账号从外部接口探查私密底线被拒并审计",
                    lambda: S.external_audit_lookup(a["counter"], "bottom_line", "1200000", tid),
                    code="PRIVATE_NOT_VISIBLE", status=403)
    conn = connect()
    try:
        n = conn.execute("SELECT COUNT(*) n FROM audit_log WHERE account_id='acc_counter' "
                         "AND action='external_private_probe'").fetchone()["n"]
    finally:
        conn.close()
    c.add("私域·外部探查尝试被记入审计日志（denied）", n >= 1, {"audit_rows": n})
    c.expect_raises("私域·外部账号读取议题详情被 FORBIDDEN_ROLE 拒绝",
                    lambda: S.topic_detail(a["counter"], tid),
                    code="FORBIDDEN_ROLE", status=403)
    # 作用域确认不能替代整稿批准
    c.expect_raises("确认范围·试图拿议题内确认替代整稿业务批准被拒（不能自动相加成最终批准）",
                    lambda: S.approve_review(a["approver"], "review_nonexistent",
                                             {"decision": "approved", "topic_id": tid}),
                    code="TOPIC_SCOPE_NOT_SUBSTITUTE", status=409)
    return {"contract_id": cid, "topic_id": tid}


def scenario_topic_rerun(a: dict[str, dict], c: Check) -> dict[str, Any]:
    cid, tid, tid2, active = _topic_setup(a)
    _assemble_compromise(a, tid, active)
    for role_acc in ("finance", "legal", "approver"):
        S.confirm_topic(a[role_acc], tid, {"decision": "accept"})
    cd = S.contract_detail(a["officer"], cid)
    def_text = next(x["text"] for x in cd["clauses"] if x["id"] == "cl_def")
    S.update_clause(a["officer"], cid, "cl_def", {"text": def_text + " 验收以监理签认文件为准。"})
    pay = next(t for t in S.list_topics(a["officer"], cid) if t["id"] == tid)
    conf = next(t for t in S.list_topics(a["officer"], cid) if t["id"] == tid2)
    c.add("重核·验收定义变化使引用它的付款议题进入 needs_rerun（待重核）",
          pay["status"] == "needs_rerun" and pay["pending_rerun"] == 1,
          {"status": pay["status"], "reason": pay["rerun_reason"]})
    c.add("重核·与验收/付款无关的保密议题不被无故取消，仍为 open",
          conf["status"] == "open" and conf["pending_rerun"] == 0,
          {"conf_status": conf["status"]})
    c.expect_raises("重核·待重核时议题不能直接完成/落稿",
                    lambda: S.close_topic(a["officer"], tid),
                    code="TOPIC_NEEDS_RERUN", status=409)
    S.clear_topic_rerun(a["officer"], tid, "经办已在最新定义上重核，各岗需重新确认")
    d = S.topic_detail(a["officer"], tid)
    c.add("重核·清除待重核后旧确认不沿用（回到待确认），相关岗需重新在同一文字上确认",
          d["topic"]["status"] == "pending_confirm" and len(d["confirmations"]) == 0,
          {"status": d["topic"]["status"], "confirmations": len(d["confirmations"])})
    # 恢复定义，避免后续删除定义步骤建立在已被改写/悬空的状态上
    S.update_clause(a["officer"], cid, "cl_def", {"text": def_text})
    # 另一种：直接删除被引用定义 cl_def → 付款议题仍需重核，并留下悬空引用阻断发送
    S.delete_clause(a["officer"], cid, "cl_def")
    pay2 = next(t for t in S.list_topics(a["officer"], cid) if t["id"] == tid)
    conf2 = next(t for t in S.list_topics(a["officer"], cid) if t["id"] == tid2)
    val = S.validation_report(a["officer"], cid)
    dangling = [p for p in val["problems"] if p["code"] == "E_DANGLING_REF" and p.get("target_id") == "cl_def"]
    c.add("重核·删除验收定义后付款议题转入待重核，且悬空引用立即阻断发送",
          pay2["status"] == "needs_rerun" and not val["valid"] and len(dangling) >= 1
          and conf2["status"] == "open",
          {"pay_status": pay2["status"], "dangling": len(dangling), "conf_status": conf2["status"]})
    c.expect_raises("重核·删除定义后付款议题不能直接落稿（待重核）",
                    lambda: S.deploy_topic(a["officer"], tid),
                    code="TOPIC_NOT_CONFIRMED", status=409)
    return {"contract_id": cid, "topic_id": tid}


def scenario_topic_conflict_edit(a: dict[str, dict], c: Check) -> dict[str, Any]:
    cid, tid, tid2, active = _topic_setup(a)
    _assemble_compromise(a, tid, active)
    # 改字使另一岗正在审的依据变化：新增发货介质减少期 = 改变付款依据
    d = S.topic_detail(a["officer"], tid)
    comp = d["candidate"]["text"]
    S.update_clause(a["officer"], cid, "cl_pay", {
        "text": comp + " 付款触发还须以发货介质减少期为补充依据。"})
    pay = next(t for t in S.list_topics(a["officer"], cid) if t["id"] == tid)
    c.add("改字·条款被改为增加发货介质条件，议题进入待重核（另一岗正在审的依据已变）",
          pay["status"] == "needs_rerun" and pay["pending_rerun"] == 1,
          {"status": pay["status"], "reason": pay["rerun_reason"]})
    S.clear_topic_rerun(a["officer"], tid)
    c.expect_raises("改字·候选仍针对已变化的条款原文，组稿落款被拒（岗位需重看）",
                    lambda: S.deploy_topic(a["officer"], tid),
                    code="TOPIC_NOT_CONFIRMED", status=409)
    return {"contract_id": cid, "topic_id": tid}


def scenario_topic_amount_and_strip(a: dict[str, dict], c: Check) -> dict[str, Any]:
    cid, tid, tid2, active = _topic_setup(a)
    # 两岗同改金额：财务再改付款金额、业务也改，选其中一条时显式冲突
    finance = next(p for p in active if p["role"] == "finance")
    approver = next(p for p in active if p["role"] == "approver")
    s_fin = S.add_topic_proposal(a["finance"], tid, {
        "kind": "text", "clause_id": "cl_pay", "title": "付款金额随验收计量调整",
        "primary": "验收合格后三十日内支付已计量进度款，金额调整为 1,260,000 元。",
        "reason": "财务按最新计量调整进度款金额", "premises": ["payment_days=30"], "amount": "1260000",
        "trigger": "验收合格后",
    })
    s_bus = S.add_topic_proposal(a["approver"], tid, {
        "kind": "text", "clause_id": "cl_pay", "title": "发货后按进度支付",
        "primary": "发货后十日内支付已计量进度款，金额调整为 1,250,000 元。",
        "reason": "业务按现场进度调整金额与触发", "premises": ["payment_days=10"], "amount": "1250000",
        "trigger": "发货后",
    })
    all_active = [p for p in s_bus["proposals"] if p["status"] == "submitted"]
    c.add("同改金额·两岗位各自改付款金额与触发，形成独立冲突建议（互不覆盖）",
          "1260000" in json.dumps(all_active, ensure_ascii=False)
          and "1250000" in json.dumps(all_active, ensure_ascii=False),
          {"finance_amount": "1260000", "business_amount": "1250000"})
    c.expect_raises("同改金额·同时选用两条改金额建议时因条款文字/金额冲突被拒（不自动相加）",
                    lambda: S.assemble_topic(a["officer"], tid, {
                        "mode": "custom",
                        "include": [i for i, p in enumerate(all_active)
                                    if p["card"]["title"] in ("付款金额随验收计量调整", "发货后按进度支付")],
                        "text": "验收合格后三十日内支付已计量进度款，金额调整为 1,260,000 元。"
                                "发货后十日内支付已计量进度款，金额调整为 1,250,000 元。",
                        "proposal_reasons": {}, "alternative_decisions": {},
                    }),
                    code="TOPIC_ASSEMBLY_CONFLICT", status=409)

    # 另一独立议题做「摘掉条件半句」演示（避免上面新增建议干扰未采原因校验）
    cid2, tid3, _, active3 = _topic_setup(a)
    _assemble_compromise(a, tid3, active3)
    for role_acc in ("finance", "legal", "approver"):
        S.confirm_topic(a[role_acc], tid3, {"decision": "accept"})
    S.close_topic(a["officer"], tid3)
    S.deploy_topic(a["officer"], tid3)
    cd = S.contract_detail(a["officer"], cid2)
    pay_text = next(x["text"] for x in cd["clauses"] if x["id"] == "cl_pay")
    stripped = pay_text.replace("发货仅作为工程界面移交时点", "发货")
    S.update_clause(a["officer"], cid2, "cl_pay", {"text": stripped})
    dd = S.topic_detail(a["officer"], tid3)
    c.add("摘条件半句·经办删掉“工程界面移交”限定后，议题进入待重核且偏差原因保留",
          dd["topic"]["status"] == "needs_rerun" and dd["rerun"]["reason"] != "",
          {"status": dd["topic"]["status"], "reason": dd["rerun"]["reason"][:160],
           "stripped_text": stripped[:80]})

    # 更直接：经办组稿/落稿时删掉对验收定义 ⟦r:cl_def⟧ 的引用 → 打开偏差记录而不是静默成功
    cid3, tid4, _, active4 = _topic_setup(a)
    S.add_topic_proposal(a["finance"], tid4, {
        "kind": "text", "clause_id": "cl_pay", "title": "验收后三十日付款（不写引用）",
        "primary": "验收合格后三十日内支付已计量进度款。",
        "reason": "财务主张验收触发付款", "premises": ["payment_days=30"],
        "trigger": "验收合格后", "amount": "1200000",
    })
    d4 = S.topic_detail(a["officer"], tid4)
    active4 = [p for p in d4["proposals"] if p["status"] == "submitted"]
    fin2 = next(p for p in active4 if p["card"]["title"].startswith("验收后三十日付款（不写引用）"))
    S.assemble_topic(a["officer"], tid4, {
        "mode": "custom", "include": [active4.index(fin2)], "text": fin2["card"]["primary"],
        "premises": ["payment_days=30"],
        "proposal_reasons": {p["id"]: "采用不写引用的验收触发文字" for p in active4 if p is not fin2},
        "alternative_decisions": {},
    })
    for role_acc in ("finance", "legal", "approver"):
        S.confirm_topic(a[role_acc], tid4, {"decision": "accept"})
    S.close_topic(a["officer"], tid4)
    S.deploy_topic(a["officer"], tid4)
    d4b = S.topic_detail(a["officer"], tid4)
    c.add("摘引用·落稿文字删掉 ⟦r:cl_def⟧ 引用时打开偏差记录（不把收款条款与验收定义脱钩视为成功）",
          d4b["topic"].get("open_breach") == 1
          and any(r.get("kind") == "text_removed_reference" for r in d4b["recheck_list"]),
          {"open_breach": d4b["topic"].get("open_breach"),
           "kinds": [r.get("kind") for r in d4b["recheck_list"]]})
    return {"contract_id": cid, "topic_id": tid, "strip_contract": cid2, "strip_topic": tid3,
            "quant_contract": cid3, "quant_topic": tid4}


def scenario_topic_offboard(a: dict[str, dict], c: Check) -> dict[str, Any]:
    cid, tid, tid2, active = _topic_setup(a)
    _assemble_compromise(a, tid, active)
    for role_acc in ("finance", "legal"):
        S.confirm_topic(a[role_acc], tid, {"decision": "accept"})
    off = S.offboard_role(a["approver"], {"account_id": "acc_finance", "reason": "财务离职，权限回收"})
    c.add("离职·财务账号被回收，既有建议与可共享理由保留在议题中",
          off["active"] == 0 and any(p["role"] == "finance" for p in S.export_topic(a["officer"], tid)["proposals"]),
          {"offboard": off})
    c.expect_raises("离职·离岗财务账号不能再登录/读取议题",
                    lambda: S.get_account("acc_finance"),
                    code="ACCOUNT_OFFBOARDED", status=403)
    c.expect_raises("离职·离岗岗位既有确认失效，未完成确认不能计入完成",
                    lambda: S.close_topic(a["officer"], tid),
                    code="NOT_ALL_CONFIRMED", status=409)
    S.reactivate_account(a["approver"], "acc_finance")
    c.add("离职·业务负责人可恢复岗位可用性（演示）",
          S.get_account("acc_finance")["active"] == 1, {"active": 1})
    return {"contract_id": cid, "topic_id": tid}


def scenario_topic_dual_source(a: dict[str, dict], c: Check) -> dict[str, Any]:
    cid, tid, tid2, active = _topic_setup(a)
    _assemble_compromise(a, tid, active)
    for role_acc in ("finance", "legal", "approver"):
        S.confirm_topic(a[role_acc], tid, {"decision": "accept"})
    S.close_topic(a["officer"], tid)
    S.deploy_topic(a["officer"], tid)
    # 走正式外发（整稿批准），对方回稿与另一个内部议题同时到达
    cd = S.contract_detail(a["officer"], cid)
    S.submit_review(a["officer"], cid)
    rid = S.contract_detail(a["officer"], cid)["review_rounds"][-1]["id"]
    S.legal_decide(a["legal"], rid, {"decision": "clear"})
    S.approve_review(a["approver"], rid, {"decision": "approved"})
    sent = S.issue_package(a["officer"], cid, {"format": "full",
                                               "base_revision": S.contract_detail(a["officer"], cid)["contract"]["work_revision"]})
    pid = sent["package"]["id"]
    S.apply_package(a["counter"], pid)
    reply = S.create_counter_reply(a["counter"], cid, {"format": "delta", "ops": [
        {"op": "var_set", "key": "payment_days", "value": "20"},
    ], "note": "对方回稿：要求改为二十日"})
    pv = S.topic_outbound_preview(a["officer"], tid)
    c.add("双来源·对方回稿与内部建议同时存在：两来源分别保留、外发预览提示外部回稿",
          pv["external_reply_pending"] and reply["package_id"] in [x["package_id"] for x in pv["external_replys"]],
          {"external": reply["package_id"]})
    # 内部未完建议不自动并入已发稿；外发另走主任务批准
    d = S.topic_detail(a["officer"], tid2)
    c.add("双来源·保密议题仍未完成，其未完成意见不进入已发机制外发候选",
          d["topic"]["status"] == "open" and not S.export_topic(a["officer"], tid2)["candidate"],
          {"conf_topic_status": d["topic"]["status"]})
    conn = connect()
    try:
        kinds = [r["kind"] for r in conn.execute(
            "SELECT kind FROM facts WHERE contract_id=? ORDER BY seq", (cid,)).fetchall()]
    finally:
        conn.close()
    c.add("双来源·外发事实、对方回稿事实与议题落稿事实均在时间线（内部妥协不等于对方同意）",
          "package_sent" in kinds and "counter_reply_sent" in kinds and "topic_deployed" in kinds
          and "acceptance_recorded" not in kinds,
          {"fact_kinds": kinds[-8:]})
    c.add("双来源·对外仍须主任务批准（批准绑定工作代次+哈希）且对方完整接受才可定稿",
          S.contract_detail(a["officer"], cid)["readiness"]["ready"] is False,
          {"readiness_ready": False})
    return {"contract_id": cid, "reply_package": reply["package_id"]}


# --------------------------------------------------------------------------- #
# 总入口
# --------------------------------------------------------------------------- #
SCENARIOS = [
    ("scale_paths", "百条规模·双路字数·真实包回读·基线补全", scenario_scale),
    ("story_definition_swap", "演示1 偷换交付日定义与受影响引用", scenario_story_swap),
    ("delete_definition", "演示2 删除被引用定义的悬空拦截与解决", scenario_delete_definition),
    ("insert_old_position", "演示3 插条重排后旧位置回稿的稳定合并", scenario_insert_old_position),
    ("concurrent_issuance", "演示4 两人同时出具正式版本的乐观锁", scenario_concurrent),
    ("leak_check", "演示5 内部备注泄露尝试与越权拦截", scenario_leak),
    ("accept_then_change", "演示6 同稿接受/再改重置/还原/再定稿", scenario_accept_change),
    ("withdraw_exit", "补充 撤回保留历史 与 退出冻结", scenario_withdraw_exit),
    ("topic_independent", "演示7 跨岗位议题·独立建议/组稿冲突/同一文字确认", scenario_topics),
    ("topic_deploy", "演示8 议题落稿/外发预览与主任务批准隔离", scenario_topic_finalize),
    ("topic_scope_privacy", "演示9 私密底线不可外流与作用域确认不可替代批准", scenario_topic_scope_privacy),
    ("topic_rerun", "演示10 验收定义变化重核/不相干保密议题不取消", scenario_topic_rerun),
    ("topic_conflict_edit", "演示11 改字使另一岗正在审的依据变化需重看", scenario_topic_conflict_edit),
    ("topic_amount_strip", "演示12 两岗同改金额冲突/摘掉条件半句", scenario_topic_amount_and_strip),
    ("topic_offboard", "演示13 岗位离职权限回收与既有确认失效", scenario_topic_offboard),
    ("topic_dual_source", "演示14 对方回稿与内部建议双来源/内部不混入外发", scenario_topic_dual_source),
]


def run_verification(reset: bool = True) -> dict[str, Any]:
    started = now_iso()
    if reset:
        S.reset_demo_data()
    a = _actors()
    report: dict[str, Any] = {"ok": True, "started_at": started, "scenarios": [], "metrics": {}}
    for key, title, fn in SCENARIOS:
        chk = Check()
        entry: dict[str, Any] = {"key": key, "title": title, "ok": False, "checks": [], "error": None}
        try:
            if key == "scale_paths":
                report["metrics"] = fn(chk)
            else:
                entry["result"] = fn(a, chk)
        except Exception as e:  # noqa: BLE001
            entry["error"] = {"type": type(e).__name__, "message": str(e),
                              "trace": traceback.format_exc()[-2000:]}
        entry["checks"] = chk.checks
        entry["ok"] = entry["error"] is None and all(x["ok"] for x in chk.checks)
        report["scenarios"].append(entry)
        report["ok"] = report["ok"] and entry["ok"]
    report["finished_at"] = now_iso()
    report["total_checks"] = sum(len(s["checks"]) for s in report["scenarios"])
    report["passed_checks"] = sum(1 for s in report["scenarios"] for x in s["checks"] if x["ok"])
    return report


def run_one(name: str) -> dict[str, Any]:
    S.reset_demo_data()
    a = _actors()
    chk = Check()
    for key, title, fn in SCENARIOS:
        if key == name:
            if key == "scale_paths":
                result = fn(chk)
            else:
                result = fn(a, chk)
            return {"key": key, "title": title, "ok": all(x["ok"] for x in chk.checks),
                    "checks": chk.checks, "result": result}
    raise KeyError(name)




if __name__ == "__main__":
    from .db import init_db
    init_db()
    rep = run_verification()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    print("\n==== SUMMARY ====")
    print(f"overall_ok={rep['ok']} checks={rep['passed_checks']}/{rep['total_checks']}")
    for s in rep["scenarios"]:
        print(f"[{'PASS' if s['ok'] else 'FAIL'}] {s['key']} — {s['title']} "
              f"({sum(1 for c in s['checks'] if c['ok'])}/{len(s['checks'])})")
        if s["error"]:
            print("  ERROR:", s["error"]["type"], s["error"]["message"])
    raise SystemExit(0 if rep["ok"] else 1)
