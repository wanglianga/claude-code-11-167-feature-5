"""建设企业合同条款协商平台 —— 文书交换协议核心引擎（纯函数，无 IO）。

设计要点（对应题目约束）：
1. 条款以稳定 id 为身份，显示序号只是按当前顺序推导的“第 N 条”；插条/重排不改旧身份。
2. 条款文字中只允许两种显式标记，引用关系与变量使用位置都由标记结构化解析，
   绝不靠全文同义词搜索猜测：
   - 变量标记：⟦v:变量key⟧      渲染为“值+单位”（金额/期限只有一个明确值与单位）
   - 条款引用：⟦r:条款id⟧       渲染为“第N条《标题》”，N 由当前顺序实时推导
3. 整稿包（full）自足携带完整 Doc；变更包（delta）只携带基线哈希 + 稳定条款增删改/
   变量操作 + 结果哈希；apply 时在深拷贝上收集全部问题，任一不合法则整体失败（原子性）。
4. 所有哈希为规范化 JSON（sort_keys、无空白）的 sha256，用于接受绑定与回读核验。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from difflib import SequenceMatcher
from typing import Any

SPEC_VERSION = "cc-contract-exchange/1.0"
DOC_SPEC = "cc-contract-doc/1.0"

# 使用 U+27E6/U+27E7 数学白方括号作为协议标记边界，避免与合同正文常见标点冲突。
VAR_RE = re.compile(r"⟦v:([A-Za-z0-9_.\-]+)⟧")
REF_RE = re.compile(r"⟦r:([A-Za-z0-9_.\-]+)⟧")

SIDES = ("A", "B")
SIDE_NAMES = {"A": "我方（建设企业）", "B": "对方（模拟收件端）"}


# --------------------------------------------------------------------------- #
# 规范化与哈希
# --------------------------------------------------------------------------- #
def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def doc_hash(doc: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(_doc_core(doc)).encode("utf-8")).hexdigest()


def payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _doc_core(doc: dict[str, Any]) -> dict[str, Any]:
    """哈希只覆盖合同实质内容（标题/双方/变量/条款），不包含传输元数据。"""
    return {
        "spec": DOC_SPEC,
        "title": doc.get("title", ""),
        "party_a": doc.get("party_a", ""),
        "party_b": doc.get("party_b", ""),
        "variables": [_norm_var(v) for v in doc.get("variables", [])],
        "clauses": [
            {"id": c["id"], "title": c.get("title", ""), "text": c.get("text", "")}
            for c in doc.get("clauses", [])
        ],
    }


def _norm_var(v: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": v["key"],
        "label": v.get("label", ""),
        "kind": v.get("kind", "text"),
        "value": str(v.get("value", "")),
        "unit": v.get("unit", ""),
        "source_clause_id": v.get("source_clause_id") or "",
    }


def make_doc(
    *,
    title: str,
    party_a: str,
    party_b: str,
    clauses: list[dict[str, str]],
    variables: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "spec": DOC_SPEC,
        "title": title,
        "party_a": party_a,
        "party_b": party_b,
        "variables": [_norm_var(v) for v in (variables or [])],
        "clauses": [
            {"id": c["id"], "title": c.get("title", ""), "text": c.get("text", "")}
            for c in clauses
        ],
    }


# --------------------------------------------------------------------------- #
# 标记解析 / 引用与变量使用位置
# --------------------------------------------------------------------------- #
def extract_var_keys(text: str) -> list[str]:
    return VAR_RE.findall(text or "")


def extract_ref_ids(text: str) -> list[str]:
    return REF_RE.findall(text or "")


def marker_spans(text: str) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    for m in VAR_RE.finditer(text or ""):
        spans.append({"kind": "var", "key": m.group(1), "start": m.start(), "end": m.end()})
    for m in REF_RE.finditer(text or ""):
        spans.append({"kind": "ref", "target": m.group(1), "start": m.start(), "end": m.end()})
    spans.sort(key=lambda s: s["start"])
    return spans


def reference_edges(doc: dict[str, Any]) -> list[dict[str, str]]:
    """所有显式条款引用边（同一对条款可多次引用，按出现位置保留）。"""
    edges: list[dict[str, str]] = []
    for c in doc.get("clauses", []):
        for target in extract_ref_ids(c.get("text", "")):
            edges.append({"source_id": c["id"], "target_id": target})
    return edges


def variable_usages(doc: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """变量 key -> 所有使用位置（条款 id + 序号 + 片段），可逐条追溯。"""
    usage: dict[str, list[dict[str, Any]]] = {v["key"]: [] for v in doc.get("variables", [])}
    for c in doc.get("clauses", []):
        for key in extract_var_keys(c.get("text", "")):
            usage.setdefault(key, []).append(
                {"clause_id": c["id"], "clause_title": c.get("title", "")}
            )
    return usage


def clause_number_map(doc: dict[str, Any]) -> dict[str, int]:
    return {c["id"]: i + 1 for i, c in enumerate(doc.get("clauses", []))}


# --------------------------------------------------------------------------- #
# 校验：悬空引用 / 缺失变量 / 金额期限单值单位
# --------------------------------------------------------------------------- #
def validate_doc(doc: dict[str, Any]) -> list[dict[str, Any]]:
    problems: list[dict[str, Any]] = []
    clauses = doc.get("clauses", [])
    ids = [c.get("id") for c in clauses]
    id_set = set(ids)

    if len(ids) != len(id_set):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        problems.append(
            {"code": "E_DUP_CLAUSE_ID", "severity": "error",
             "message": f"存在重复的稳定条款 id：{', '.join(dupes)}", "clause_id": None}
        )

    var_keys = {v["key"] for v in doc.get("variables", [])}
    for v in doc.get("variables", []):
        kind = v.get("kind", "text")
        if kind in ("amount", "term"):
            if str(v.get("value", "")).strip() == "":
                problems.append({"code": "E_VAR_NO_VALUE", "severity": "error",
                                 "message": f"{'金额' if kind == 'amount' else '期限'}变量「{v.get('label') or v['key']}」缺少明确值",
                                 "variable_key": v["key"]})
            if str(v.get("unit", "")).strip() == "":
                problems.append({"code": "E_VAR_NO_UNIT", "severity": "error",
                                 "message": f"{'金额' if kind == 'amount' else '期限'}变量「{v.get('label') or v['key']}」缺少单位",
                                 "variable_key": v["key"]})
            try:
                float(str(v.get("value", "")).replace(",", ""))
            except (ValueError, TypeError):
                problems.append({"code": "E_VAR_NOT_NUMERIC", "severity": "error",
                                 "message": f"{'金额' if kind == 'amount' else '期限'}变量「{v.get('label') or v['key']}」的值不是明确数值：{v.get('value')!r}",
                                 "variable_key": v["key"]})

    no_map = clause_number_map(doc)
    title_map = {c["id"]: c.get("title", "") for c in clauses}
    for c in clauses:
        cid = c["id"]
        if not c.get("title", "").strip():
            problems.append({"code": "E_CLAUSE_NO_TITLE", "severity": "error",
                             "message": f"条款 {cid} 缺少标题", "clause_id": cid})
        if not c.get("text", "").strip():
            problems.append({"code": "E_CLAUSE_EMPTY_TEXT", "severity": "error",
                             "message": f"第 {no_map.get(cid)} 条「{c.get('title','')}」正文为空",
                             "clause_id": cid})
        for target in extract_ref_ids(c.get("text", "")):
            if target not in id_set:
                problems.append({
                    "code": "E_DANGLING_REF", "severity": "error",
                    "message": f"第 {no_map.get(cid)} 条「{c.get('title','')}」引用了不存在的稳定条款 {target}（悬空引用，编号变化不能修复身份）",
                    "clause_id": cid, "target_id": target,
                })
            elif target == cid:
                problems.append({"code": "E_SELF_REF", "severity": "warning",
                                "message": f"第 {no_map.get(cid)} 条引用了自身", "clause_id": cid})
        for key in extract_var_keys(c.get("text", "")):
            if key not in var_keys:
                problems.append({"code": "E_MISSING_VAR", "severity": "error",
                                  "message": f"第 {no_map.get(cid)} 条「{c.get('title','')}」使用了未定义变量 ⟦v:{key}⟧",
                                  "clause_id": cid, "variable_key": key})
    return problems


def has_blocking_problem(problems: list[dict[str, Any]]) -> bool:
    return any(p.get("severity") == "error" for p in problems)


# --------------------------------------------------------------------------- #
# 渲染：标记 -> 可读文字（引用序号实时推导）
# --------------------------------------------------------------------------- #
def _format_var_value(v: dict[str, Any]) -> str:
    value = str(v.get("value", ""))
    unit = v.get("unit", "") or ""
    if v.get("kind") == "amount":
        try:
            num = float(value.replace(",", ""))
            if num == int(num):
                value = f"{int(num):,}"
            else:
                value = f"{num:,.2f}"
        except (ValueError, TypeError):
            pass
    return f"{value}{unit}"


def render_text(text: str, doc: dict[str, Any]) -> str:
    var_map = {v["key"]: v for v in doc.get("variables", [])}
    no_map = clause_number_map(doc)
    title_map = {c["id"]: c.get("title", "") for c in doc.get("clauses", [])}

    def _var(m: re.Match) -> str:
        v = var_map.get(m.group(1))
        if not v:
            return m.group(0)
        return _format_var_value(v)

    def _ref(m: re.Match) -> str:
        tid = m.group(1)
        if tid in no_map:
            return f"第{no_map[tid]}条《{title_map.get(tid, '')}》"
        return m.group(0)

    text = VAR_RE.sub(_var, text or "")
    text = REF_RE.sub(_ref, text)
    return text


def render_doc(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": c["id"],
            "no": i + 1,
            "title": c.get("title", ""),
            "raw_text": c.get("text", ""),
            "text": render_text(c.get("text", ""), doc),
            "refs": extract_ref_ids(c.get("text", "")),
            "vars": extract_var_keys(c.get("text", "")),
        }
        for i, c in enumerate(doc.get("clauses", []))
    ]


# --------------------------------------------------------------------------- #
# 字符级差异（中文友好，基于 difflib）
# --------------------------------------------------------------------------- #
def diff_text_segments(old: str, new: str) -> list[dict[str, str]]:
    old = old or ""
    new = new or ""
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    segments: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            segments.append({"op": "equal", "text": old[i1:i2]})
        elif tag == "delete":
            segments.append({"op": "del", "text": old[i1:i2]})
        elif tag == "insert":
            segments.append({"op": "add", "text": new[j1:j2]})
        else:  # replace
            if old[i1:i2]:
                segments.append({"op": "del", "text": old[i1:i2]})
            if new[j1:j2]:
                segments.append({"op": "add", "text": new[j1:j2]})
    return segments


def _var_brief(v: dict[str, Any]) -> dict[str, Any]:
    return {"key": v["key"], "label": v.get("label", ""), "kind": v.get("kind", "text"),
            "value": str(v.get("value", "")), "unit": v.get("unit", "")}


# --------------------------------------------------------------------------- #
# 文档差异 + 受影响引用分析
# --------------------------------------------------------------------------- #
def diff_docs(old_doc: dict[str, Any], new_doc: dict[str, Any]) -> dict[str, Any]:
    old_clauses = {c["id"]: c for c in old_doc.get("clauses", [])}
    new_clauses = {c["id"]: c for c in new_doc.get("clauses", [])}
    old_order = [c["id"] for c in old_doc.get("clauses", [])]
    new_order = [c["id"] for c in new_doc.get("clauses", [])]
    old_no = {cid: i + 1 for i, cid in enumerate(old_order)}
    new_no = {cid: i + 1 for i, cid in enumerate(new_order)}

    added = [{"id": cid, "no": new_no[cid], "title": new_clauses[cid].get("title", ""),
              "text": new_clauses[cid].get("text", "")}
             for cid in new_order if cid not in old_clauses]
    deleted = [{"id": cid, "no": old_no[cid], "title": old_clauses[cid].get("title", ""),
                "text": old_clauses[cid].get("text", "")}
               for cid in old_order if cid not in new_clauses]

    modified: list[dict[str, Any]] = []
    for cid in new_order:
        if cid not in old_clauses:
            continue
        o, n = old_clauses[cid], new_clauses[cid]
        field_changes = []
        if o.get("title", "") != n.get("title", ""):
            field_changes.append("title")
        if o.get("text", "") != n.get("text", ""):
            field_changes.append("text")
        if field_changes:
            modified.append({
                "id": cid,
                "old_no": old_no[cid], "new_no": new_no[cid],
                "old_title": o.get("title", ""), "new_title": n.get("title", ""),
                "field_changes": field_changes,
                "text_diff": diff_text_segments(o.get("text", ""), n.get("text", ""))
                if "text" in field_changes else None,
                "title_diff": diff_text_segments(o.get("title", ""), n.get("title", ""))
                if "title" in field_changes else None,
            })

    order_changes = []
    for cid in new_order:
        if cid in old_no and old_no[cid] != new_no[cid]:
            order_changes.append({"id": cid, "title": new_clauses[cid].get("title", ""),
                                  "old_no": old_no[cid], "new_no": new_no[cid]})

    old_vars = {v["key"]: v for v in old_doc.get("variables", [])}
    new_vars = {v["key"]: v for v in new_doc.get("variables", [])}
    variable_changes = []
    for key in list(new_vars) + [k for k in old_vars if k not in new_vars]:
        ov, nv = old_vars.get(key), new_vars.get(key)
        if ov is None:
            variable_changes.append({"key": key, "change": "added", "new": _var_brief(nv)})
        elif nv is None:
            variable_changes.append({"key": key, "change": "deleted", "old": _var_brief(ov)})
        else:
            changes = {}
            for field in ("label", "kind", "value", "unit", "source_clause_id"):
                if str(ov.get(field, "")) != str(nv.get(field, "")):
                    changes[field] = {"old": ov.get(field, ""), "new": nv.get(field, "")}
            if changes:
                usages = variable_usages(new_doc).get(key, []) or variable_usages(old_doc).get(key, [])
                variable_changes.append({"key": key, "change": "modified", "changes": changes,
                                         "usage_locations": usages})

    # 受影响引用：凡边的任一端条款被增/删/改，或目标序号因重排变化，都列出。
    touched = {m["id"] for m in modified} | {a["id"] for a in added} | {d["id"] for d in deleted}
    reordered_targets = {o["id"] for o in order_changes}
    affected_refs: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str]] = set()
    for edge in reference_edges(new_doc) + reference_edges(old_doc):
        s, t = edge["source_id"], edge["target_id"]
        key = (s, t)
        reasons = []
        if t in {d["id"] for d in deleted}:
            reasons.append("target_deleted")
        if t in touched and t not in {d["id"] for d in deleted}:
            reasons.append("target_changed")
        if s in touched:
            reasons.append("source_changed")
        if t in reordered_targets and "target_reordered" not in reasons:
            reasons.append("target_reordered")
        old_label = f"第{old_no[t]}条《{old_clauses.get(t, {}).get('title', '')}》" if t in old_no else None
        new_label = f"第{new_no[t]}条《{new_clauses.get(t, {}).get('title', '')}》" if t in new_no else None
        if reasons and key not in seen_edges:
            seen_edges.add(key)
            affected_refs.append({
                "source_id": s,
                "source_title": new_clauses.get(s, {}).get("title") or old_clauses.get(s, {}).get("title", ""),
                "target_id": t,
                "target_title": new_clauses.get(t, {}).get("title") or old_clauses.get(t, {}).get("title", ""),
                "reasons": reasons,
                "old_label": old_label,
                "new_label": new_label,
                "label_changed": old_label != new_label,
            })

    problems = validate_doc(new_doc)
    return {
        "added": added,
        "deleted": deleted,
        "modified": modified,
        "order_changes": order_changes,
        "variable_changes": variable_changes,
        "affected_refs": affected_refs,
        "edges": reference_edges(new_doc),
        "problems": problems,
        "summary": {
            "added": len(added), "deleted": len(deleted), "modified": len(modified),
            "reordered": len(order_changes), "variables_changed": len(variable_changes),
            "affected_refs": len(affected_refs),
            "errors": sum(1 for p in problems if p["severity"] == "error"),
        },
    }


# --------------------------------------------------------------------------- #
# 变更操作生成与原子应用
# --------------------------------------------------------------------------- #
def ops_from_diff(old_doc: dict[str, Any], new_doc: dict[str, Any]) -> list[dict[str, Any]]:
    """由两版完整文档推导稳定条款操作（delta 包的 ops）。"""
    old_clauses = {c["id"]: c for c in old_doc.get("clauses", [])}
    new_clauses = {c["id"]: c for c in new_doc.get("clauses", [])}
    old_order = [c["id"] for c in old_doc.get("clauses", [])]
    new_order = [c["id"] for c in new_doc.get("clauses", [])]
    ops: list[dict[str, Any]] = []

    for cid in old_order:
        if cid not in new_clauses:
            ops.append({"op": "delete", "clause_id": cid})
    for idx, cid in enumerate(new_order):
        c = new_clauses[cid]
        if cid not in old_clauses:
            ops.append({"op": "add", "at_index": idx,
                        "clause": {"id": cid, "title": c.get("title", ""), "text": c.get("text", "")}})
        else:
            o = old_clauses[cid]
            op: dict[str, Any] = {"op": "update", "clause_id": cid}
            if o.get("title", "") != c.get("title", ""):
                op["title"] = c.get("title", "")
            if o.get("text", "") != c.get("text", ""):
                op["text"] = c.get("text", "")
            if len(op) > 2:
                ops.append(op)
    old_vars = {v["key"]: v for v in old_doc.get("variables", [])}
    for v in new_doc.get("variables", []):
        ov = old_vars.get(v["key"])
        if ov is None:
            ops.append({"op": "var_set", "variable": _norm_var(v)})
        else:
            fields = {f: v.get(f, "") for f in ("label", "kind", "value", "unit", "source_clause_id")
                      if str(ov.get(f, "")) != str(v.get(f, ""))}
            if fields:
                ops.append({"op": "var_set", "key": v["key"], **fields})
    if old_order != new_order:
        ops.append({"op": "reorder", "ordered_ids": new_order})
    return ops


def apply_delta(pkg: dict[str, Any], base_doc: dict[str, Any] | None) -> dict[str, Any]:
    """在 base_doc 上原子应用 delta 包。

    返回 {ok, doc, problems}。任何前置条件不满足或应用后校验失败都收集为 problems，
    调用方必须据此保持原稿不变（不允许应用半份操作）。
    """
    problems: list[dict[str, Any]] = []
    if pkg.get("format") != "delta":
        return {"ok": False, "doc": None,
                "problems": [{"code": "E_BAD_FORMAT", "severity": "error", "message": "该包不是变更包"}]}
    if base_doc is None:
        return {"ok": False, "doc": None,
                "problems": [{"code": "E_BASELINE_MISSING", "severity": "error",
                              "message": "接收端没有可用于套用变更包的基线完整稿（基线已被清除或缺失），须先补送整稿"}]}
    baseline = pkg.get("baseline", {})
    base_hash = doc_hash(base_doc)
    if baseline.get("content_hash") and base_hash != baseline["content_hash"]:
        problems.append({
            "code": "E_BASELINE_HASH", "severity": "error",
            "message": f"基线不一致：变更包基于 {baseline['content_hash'][:12]}…，接收端当前基线为 {base_hash[:12]}…；"
                       "不能按当前显示第几条套旧改动，须以稳定条款重新对齐或补送整稿",
            "package_baseline": baseline["content_hash"], "local_baseline": base_hash,
        })

    doc = copy.deepcopy(base_doc)
    doc.setdefault("clauses", [])
    doc.setdefault("variables", [])
    ids = {c["id"] for c in doc["clauses"]}
    var_keys = {v["key"] for v in doc["variables"]}

    for i, op in enumerate(pkg.get("ops", [])):
        kind = op.get("op")
        try:
            if kind == "add":
                c = op.get("clause") or {}
                cid = c.get("id")
                if not cid:
                    problems.append({"code": "E_OP_BAD", "severity": "error", "op_index": i,
                                     "message": "add 操作缺少 clause.id"})
                elif cid in ids:
                    problems.append({"code": "E_OP_DUP", "severity": "error", "op_index": i,
                                     "message": f"add 的稳定条款 {cid} 已存在于基线"})
                else:
                    idx = int(op.get("at_index", len(doc["clauses"])))
                    idx = max(0, min(idx, len(doc["clauses"])))
                    doc["clauses"].insert(idx, {"id": cid, "title": c.get("title", ""),
                                                "text": c.get("text", "")})
                    ids.add(cid)
            elif kind == "update":
                cid = op.get("clause_id")
                target = next((c for c in doc["clauses"] if c["id"] == cid), None)
                if target is None:
                    problems.append({"code": "E_OP_TARGET_MISSING", "severity": "error",
                                     "op_index": i, "clause_id": cid,
                                     "message": f"update 目标稳定条款 {cid} 不在基线中"})
                else:
                    if "title" in op:
                        target["title"] = op["title"]
                    if "text" in op:
                        target["text"] = op["text"]
            elif kind == "delete":
                cid = op.get("clause_id")
                before = len(doc["clauses"])
                doc["clauses"] = [c for c in doc["clauses"] if c["id"] != cid]
                if len(doc["clauses"]) == before:
                    problems.append({"code": "E_OP_TARGET_MISSING", "severity": "error",
                                     "op_index": i, "clause_id": cid,
                                     "message": f"delete 目标稳定条款 {cid} 不在基线中"})
                else:
                    ids.discard(cid)
            elif kind == "reorder":
                ordered = op.get("ordered_ids", [])
                if set(ordered) != ids or len(ordered) != len(ids):
                    problems.append({"code": "E_REORDER_SET", "severity": "error", "op_index": i,
                                     "message": "reorder 的 ordered_ids 与当前条款集合不一致，拒绝重排"})
                else:
                    by_id = {c["id"]: c for c in doc["clauses"]}
                    doc["clauses"] = [by_id[cid] for cid in ordered]
            elif kind == "var_set":
                v = op.get("variable") or {}
                key = op.get("key") or v.get("key")
                if not key:
                    problems.append({"code": "E_OP_BAD", "severity": "error", "op_index": i,
                                     "message": "var_set 缺少 key"})
                else:
                    fields = {k: op[k] for k in ("label", "kind", "value", "unit", "source_clause_id")
                              if k in op}
                    if v:
                        fields.setdefault("label", v.get("label", ""))
                        fields.setdefault("kind", v.get("kind", "text"))
                        fields.setdefault("value", v.get("value", ""))
                        fields.setdefault("unit", v.get("unit", ""))
                        fields.setdefault("source_clause_id", v.get("source_clause_id") or "")
                    target = next((x for x in doc["variables"] if x["key"] == key), None)
                    if target is None:
                        doc["variables"].append({"key": key, **_norm_var({"key": key, **fields})})
                        var_keys.add(key)
                    else:
                        target.update({k: str(val) for k, val in fields.items()})
            else:
                problems.append({"code": "E_OP_UNKNOWN", "severity": "error", "op_index": i,
                                 "message": f"未知操作类型：{kind!r}"})
        except Exception as exc:  # 单操作异常也收集，不允许半份生效
            problems.append({"code": "E_OP_EXCEPTION", "severity": "error", "op_index": i,
                             "message": f"操作 {i}（{kind}）执行异常：{exc}"})

    problems.extend(validate_doc(doc))
    result_hash = doc_hash(doc)
    claimed = pkg.get("result_hash")
    if claimed and result_hash != claimed:
        problems.append({
            "code": "E_RESULT_HASH", "severity": "error",
            "message": f"应用结果哈希 {result_hash[:12]}… 与包声明结果 {str(claimed)[:12]}… 不一致，操作集可能被篡改或生成有误",
        })
    return {"ok": not has_blocking_problem(problems), "doc": doc if not problems or True else None,
            "problems": problems, "result_hash": result_hash}


# --------------------------------------------------------------------------- #
# 两种规范的包生成
# --------------------------------------------------------------------------- #
def build_full_package(
    *,
    package_id: str,
    contract_id: str,
    round_no: int,
    sender_side: str,
    doc: dict[str, Any],
    created_at: str,
    note: str = "",
) -> dict[str, Any]:
    core = _doc_core(doc)
    return {
        "protocol": "construction-contract-exchange",
        "spec_version": SPEC_VERSION,
        "format": "full",
        "package_id": package_id,
        "contract_id": contract_id,
        "round_no": round_no,
        "sender_side": sender_side,
        "recipient_side": "B" if sender_side == "A" else "A",
        "created_at": created_at,
        "note": note,
        "document": core,
        "document_hash": doc_hash(core),
        "clause_count": len(core["clauses"]),
        "clause_text_chars": sum(len(c["text"]) for c in core["clauses"]),
        "variable_count": len(core["variables"]),
    }


def build_delta_package(
    *,
    package_id: str,
    contract_id: str,
    round_no: int,
    sender_side: str,
    base_doc: dict[str, Any],
    new_doc: dict[str, Any],
    created_at: str,
    ops: list[dict[str, Any]] | None = None,
    note: str = "",
) -> dict[str, Any]:
    if ops is None:
        ops = ops_from_diff(base_doc, new_doc)
    return {
        "protocol": "construction-contract-exchange",
        "spec_version": SPEC_VERSION,
        "format": "delta",
        "package_id": package_id,
        "contract_id": contract_id,
        "round_no": round_no,
        "sender_side": sender_side,
        "recipient_side": "B" if sender_side == "A" else "A",
        "created_at": created_at,
        "note": note,
        "baseline": {
            "content_hash": doc_hash(base_doc),
            "clause_count": len(base_doc.get("clauses", [])),
            "clause_ids": [c["id"] for c in base_doc.get("clauses", [])],
            "variable_keys": [v["key"] for v in base_doc.get("variables", [])],
        },
        "ops": ops,
        "result_hash": doc_hash(new_doc),
        "op_count": len(ops),
        "ops_text_chars": sum(
            len((op.get("clause") or {}).get("text", "")) + len(op.get("text", "") or "")
            for op in ops if op.get("op") in ("add", "update")
        ),
    }


def readback_package(pkg: dict[str, Any], baseline_doc: dict[str, Any] | None = None) -> dict[str, Any]:
    """回读核验：把真实生成的包重新解析并重建完整合同，校验哈希与完整性。"""
    fmt = pkg.get("format")
    if fmt == "full":
        doc = pkg.get("document")
        problems = validate_doc(doc)
        ok_hash = doc_hash(doc) == pkg.get("document_hash")
        return {
            "ok": ok_hash and not has_blocking_problem(problems),
            "format": "full",
            "doc": doc,
            "problems": problems + ([] if ok_hash else [{"code": "E_HASH", "severity": "error",
                                                          "message": "整稿哈希核验失败"}]),
            "reconstructed_hash": doc_hash(doc),
            "expected_hash": pkg.get("document_hash"),
            "clause_text_chars": sum(len(c["text"]) for c in doc.get("clauses", [])),
        }
    if fmt == "delta":
        applied = apply_delta(pkg, baseline_doc)
        return {
            "ok": applied["ok"],
            "format": "delta",
            "doc": applied["doc"],
            "problems": applied["problems"],
            "reconstructed_hash": applied["result_hash"],
            "expected_hash": pkg.get("result_hash"),
            "clause_text_chars": sum(len(c["text"]) for c in (applied["doc"] or {}).get("clauses", [])),
        }
    return {"ok": False, "format": fmt, "doc": None,
            "problems": [{"code": "E_BAD_FORMAT", "severity": "error", "message": f"未知包格式 {fmt}"}]}


def package_payload_chars(pkg: dict[str, Any]) -> int:
    """传输载荷的序列化字符数（含协议元数据），用于与纯条款文字量分开统计。"""
    return len(canonical_json(pkg))


# --------------------------------------------------------------------------- #
# 稳定身份三方合并（插条后旧位置回稿的正确处理）
# --------------------------------------------------------------------------- #
def merge_by_stable_id(
    ancestor: dict[str, Any], current: dict[str, Any], incoming: dict[str, Any]
) -> dict[str, Any]:
    """以共同祖先为基准，按稳定条款 id 合并 current（我方最新稿）与 incoming（对方旧稿回件）。

    - 仅 incoming 相对祖先改动 -> 采纳 incoming
    - 仅 current 相对祖先改动 -> 保留 current（含插入的新条）
    - 两边都改同一稳定条款 -> 冲突，不自动覆盖
    - 一方删除而另一方修改 -> 冲突
    变量按 key 做同样的三方合并。
    """
    a_c = {c["id"]: c for c in ancestor.get("clauses", [])}
    c_c = {c["id"]: c for c in current.get("clauses", [])}
    i_c = {c["id"]: c for c in incoming.get("clauses", [])}
    ids = list(dict.fromkeys(
        [c["id"] for c in ancestor.get("clauses", [])]
        + [c["id"] for c in current.get("clauses", [])]
        + [c["id"] for c in incoming.get("clauses", [])]
    ))

    merged_clauses: list[dict[str, str]] = []
    conflicts: list[dict[str, Any]] = []
    applied_incoming: list[str] = []
    kept_current: list[str] = []
    for cid in ids:
        a, cur, inc = a_c.get(cid), c_c.get(cid), i_c.get(cid)
        if cur is None and inc is None and a is None:
            continue
        cur_changed = cur is not None and (a is None or cur != a)
        inc_changed = inc is not None and (a is None or inc != a)
        if cur is None and inc is not None:
            # current 删除、incoming 保留/修改
            if inc_changed and a is not None and cid in c_c:
                conflicts.append({"type": "delete_vs_modify", "clause_id": cid,
                                  "message": f"条款 {cid} 在我方稿中被删除、在对方回稿中被修改，需人工裁决"})
            merged_clauses.append(inc)
            applied_incoming.append(cid)
        elif inc is None and cur is not None:
            merged_clauses.append(cur)
            kept_current.append(cid)
        elif cur is not None and inc is not None:
            if cur_changed and inc_changed and cur != inc:
                conflicts.append({"type": "both_modified", "clause_id": cid,
                                  "title": cur.get("title", ""),
                                  "message": f"条款 {cid}「{cur.get('title','')}」双方均改过，不能自动合并"})
                merged_clauses.append(cur)  # 暂保留我方，冲突上交
                kept_current.append(cid)
            elif inc_changed and not cur_changed:
                merged_clauses.append(inc)
                applied_incoming.append(cid)
            else:
                merged_clauses.append(cur)
                kept_current.append(cid)
        else:  # 两边都删
            continue

    # 顺序：以 current 顺序为骨架，incoming 独有条款追加到末尾（稳定 id 不依赖位置）
    cur_order = [c["id"] for c in current.get("clauses", [])]
    merged_map = {c["id"]: c for c in merged_clauses}
    ordered_ids = [cid for cid in cur_order if cid in merged_map]
    ordered_ids += [cid for cid in merged_map if cid not in ordered_ids]
    merged_clauses = [merged_map[cid] for cid in ordered_ids]

    # 变量三方合并
    a_v = {v["key"]: v for v in ancestor.get("variables", [])}
    c_v = {v["key"]: v for v in current.get("variables", [])}
    i_v = {v["key"]: v for v in incoming.get("variables", [])}
    m_vars: list[dict[str, Any]] = []
    for key in list(dict.fromkeys(list(a_v) + list(c_v) + list(i_v))):
        av, cv, iv = a_v.get(key), c_v.get(key), i_v.get(key)
        cv_chg = cv is not None and (av is None or _norm_var(cv) != _norm_var(av))
        iv_chg = iv is not None and (av is None or _norm_var(iv) != _norm_var(av))
        if cv is not None and iv is not None and cv_chg and iv_chg and _norm_var(cv) != _norm_var(iv):
            conflicts.append({"type": "variable_both_modified", "variable_key": key,
                              "message": f"变量 {key} 双方均改过，需人工裁决"})
            m_vars.append(cv)
        elif iv is not None and (iv_chg or cv is None):
            m_vars.append(iv)
        elif cv is not None:
            m_vars.append(cv)
        elif iv is not None:
            m_vars.append(iv)

    merged_doc = make_doc(title=current.get("title") or incoming.get("title", ""),
                          party_a=current.get("party_a", ""), party_b=current.get("party_b", ""),
                          clauses=merged_clauses, variables=m_vars)
    return {"doc": merged_doc, "conflicts": conflicts,
            "applied_incoming": applied_incoming, "kept_current": kept_current}


# --------------------------------------------------------------------------- #
# 演示用固定语料
# --------------------------------------------------------------------------- #
STORY_PARTY_A = "华晟建设发展有限公司"
STORY_PARTY_B = "宏基建设集团有限公司"
STORY_TITLE = "宏基建设产业园一期工程施工合同（协商稿）"


def story_doc() -> dict[str, Any]:
    """题目开篇故事的 8 条示范合同：违约期限与被引用的交付日定义联动。"""
    clauses = [
        {
            "id": "cl_def",
            "title": "定义与交付日",
            "text": "1.1 本合同所称“交付日”，指承包人完成全部承包范围工程、经发包人组织竣工验收并签署接收文件的日期，"
                    "计划交付日为 ⟦v:delivery_date⟧。交付日的认定以本条定义为准，任何其他条款不得另行解释。",
        },
        {
            "id": "cl_party",
            "title": "合同主体与承包范围",
            "text": "1.2 发包人 ⟦v:party_a⟧ 将宏基建设产业园一期工程发包给承包人 ⟦v:party_b⟧；"
                    "承包范围包括土建、机电安装、室外管网及配套绿化，具体以工程量清单与图纸为准。",
        },
        {
            "id": "cl_price",
            "title": "合同价款与支付",
            "text": "2.1 本合同含税总价为 ⟦v:contract_amount⟧，其中预付款为 ⟦v:advance_amount⟧，"
                    "预付款于合同生效且承包人提交等额保函后十个工作日内支付；进度款按月计量支付已完工程量的百分之八十。",
        },
        {
            "id": "cl_construct",
            "title": "施工组织与质量标准",
            "text": "3.1 承包人应按经审查合格的施工图、国家现行施工质量验收规范及发包人批准的施工组织设计组织施工，"
                    "工程质量应达到合格标准；关键工序隐蔽前须经监理与发包人代表共同验收并留存影像资料。",
        },
        {
            "id": "cl_safety",
            "title": "安全文明施工",
            "text": "4.1 承包人对施工现场安全生产负总责，应落实扬尘治理、噪声控制、临边防护与动火审批制度，"
                    "发生安全事故应立即报告并采取应急措施；安全文明施工费专款专用，不得挪作他用。",
        },
        {
            "id": "cl_breach",
            "title": "逾期违约与合同解除",
            "text": "5.1 承包人逾期交付工程的，每逾期一日按合同总价的 ⟦v:penalty_ratio⟧ 向发包人支付违约金；"
                    "逾期超过 ⟦v:breach_term⟧ 的，发包人有权解除合同并要求赔偿损失。"
                    "逾期起算与截止均以 ⟦r:cl_def⟧ 定义的交付日（⟦v:delivery_date⟧）为基准。",
        },
        {
            "id": "cl_accept",
            "title": "竣工验收与移交",
            "text": "6.1 工程完工后承包人应提交竣工报告与完整质保资料，发包人应在收到报告后十五日内组织验收；"
                    "验收合格的，双方签署移交文件，⟦r:cl_def⟧ 项下交付日以签署日为准；验收不合格的，承包人应限期返修并承担费用。",
        },
        {
            "id": "cl_misc",
            "title": "争议解决与附则",
            "text": "7.1 本合同的订立、效力、解释与争议解决均适用中华人民共和国法律（本平台条款为虚构商业约定，不构成真实法律意见）；"
                    "争议协商不成的，向工程所在地有管辖权的人民法院起诉。本合同未尽事宜由双方另行书面协商。",
        },
    ]
    variables = [
        {"key": "party_a", "label": "发包人", "kind": "text", "value": STORY_PARTY_A, "unit": "",
         "source_clause_id": "cl_party"},
        {"key": "party_b", "label": "承包人", "kind": "text", "value": STORY_PARTY_B, "unit": "",
         "source_clause_id": "cl_party"},
        {"key": "contract_amount", "label": "合同含税总价", "kind": "amount", "value": "12800000", "unit": "元",
         "source_clause_id": "cl_price"},
        {"key": "advance_amount", "label": "预付款金额", "kind": "amount", "value": "1280000", "unit": "元",
         "source_clause_id": "cl_price"},
        {"key": "delivery_date", "label": "计划交付日", "kind": "date", "value": "2027-06-30", "unit": "",
         "source_clause_id": "cl_def"},
        {"key": "breach_term", "label": "逾期解约宽限期限", "kind": "term", "value": "15", "unit": "日",
         "source_clause_id": "cl_breach"},
        {"key": "penalty_ratio", "label": "日违约金比例", "kind": "ratio", "value": "0.0005", "unit": "（合同总价比例）",
         "source_clause_id": "cl_breach"},
    ]
    return make_doc(title=STORY_TITLE, party_a=STORY_PARTY_A, party_b=STORY_PARTY_B,
                    clauses=clauses, variables=variables)


def negotiation_doc() -> dict[str, Any]:
    """跨岗位议题演示合同：付款触发条款引用「验收」定义；另有一条互不相干的保密条款。"""
    clauses = [
        {
            "id": "cl_def",
            "title": "定义与验收",
            "text": "1.1 本合同所称“验收”，指承包人完成全部承包范围工程、经发包人组织竣工验收并签署接收文件的日期与行为；"
                    "计划交付日为 ⟦v:delivery_date⟧。验收是否合格以本条定义为准，付款类条款不得另行解释验收标准。",
        },
        {
            "id": "cl_price",
            "title": "合同价款",
            "text": "2.1 本合同含税总价为 ⟦v:contract_amount⟧，预付款为 ⟦v:advance_amount⟧；"
                    "进度款按月计量，已完工程量的百分之八十按下列付款条件支付。",
        },
        {
            "id": "cl_pay",
            "title": "付款条件与期限",
            "text": "2.2 进度款付款触发条件以 ⟦r:cl_def⟧ 项下验收结果确定：验收合格后 ⟦v:payment_days⟧ 内支付已计量进度款 "
                    "⟦v:payment_amount⟧；付款触发、期限与金额均由本条明确约定，不得以发货时点替代验收时点。",
        },
        {
            "id": "cl_breach",
            "title": "逾期违约与合同解除",
            "text": "5.1 承包人逾期交付工程的，每逾期一日按合同总价的 ⟦v:penalty_ratio⟧ 向发包人支付违约金；"
                    "逾期超过 ⟦v:breach_term⟧ 的，发包人有权解除合同并要求赔偿损失。逾期起算以 ⟦r:cl_def⟧ 定义的交付日为基准。",
        },
        {
            "id": "cl_conf",
            "title": "保密义务",
            "text": "8.1 双方对在协商与履约过程中知悉的对方商业秘密、报价资料与技术文件负有保密义务，"
                    "未经对方书面同意不得向第三方披露；保密义务不因合同终止而消灭。",
        },
        {
            "id": "cl_misc",
            "title": "争议解决与附则",
            "text": "9.1 本合同的订立、效力、解释与争议解决均适用中华人民共和国法律（本平台条款为虚构商业约定，不构成真实法律意见）；"
                    "争议协商不成的，向工程所在地有管辖权的人民法院起诉。",
        },
    ]
    variables = [
        {"key": "delivery_date", "label": "计划交付日", "kind": "date", "value": "2027-06-30", "unit": "",
         "source_clause_id": "cl_def"},
        {"key": "contract_amount", "label": "合同含税总价", "kind": "amount", "value": "12800000", "unit": "元",
         "source_clause_id": "cl_price"},
        {"key": "advance_amount", "label": "预付款金额", "kind": "amount", "value": "1280000", "unit": "元",
         "source_clause_id": "cl_price"},
        {"key": "payment_days", "label": "验收后付款期限", "kind": "term", "value": "30", "unit": "日",
         "source_clause_id": "cl_pay"},
        {"key": "payment_amount", "label": "进度款金额", "kind": "amount", "value": "1200000", "unit": "元",
         "source_clause_id": "cl_pay"},
        {"key": "breach_term", "label": "逾期解约宽限期限", "kind": "term", "value": "15", "unit": "日",
         "source_clause_id": "cl_breach"},
        {"key": "penalty_ratio", "label": "日违约金比例", "kind": "ratio", "value": "0.0005", "unit": "（合同总价比例）",
         "source_clause_id": "cl_breach"},
    ]
    return make_doc(title=NEGOTIATION_TITLE, party_a=STORY_PARTY_A, party_b=STORY_PARTY_B,
                    clauses=clauses, variables=variables)


NEGOTIATION_TITLE = "宏基建设产业园一期工程·付款条件协商合同"


def hundred_char_text(index: int, round_no: int = 0) -> str:
    """生成恰好 100 个字符的规模语料（Python 按码点计数；中文每字计 1）。"""
    core = (
        f"示范条款{index + 1:03d}号（第{round_no}轮文本）：建设工程施工双方就工序衔接、质量验收、"
        "安全文明、材料供应、进度计划、计量支付与保修责任等事项作出明确约定，"
        "任何变更均须以稳定条款编号和显式引用为准并留痕确认，不得按显示序号套用旧稿。"
    )
    return (core * 4)[:100]


def scale_doc(n: int = 100, round_no: int = 0, prefix: str = "规模合同") -> dict[str, Any]:
    clauses = [
        {"id": f"sc_{i + 1:03d}", "title": f"第{i + 1:03d}条 示范约定{i + 1:03d}",
         "text": hundred_char_text(i, round_no)}
        for i in range(n)
    ]
    return make_doc(title=f"{prefix}（{n}条×100字）", party_a=STORY_PARTY_A, party_b=STORY_PARTY_B,
                    clauses=clauses, variables=[])


def char_len(s: str) -> int:
    return len(s or "")
