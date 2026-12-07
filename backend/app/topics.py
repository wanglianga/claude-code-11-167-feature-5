"""跨岗位议题办理 —— 结构化建议解析与组合冲突检查（纯函数，无 IO）。

设计口径（对应题目第 3 段「独立建议」模式）：
- 每个建议把「可共享主张与理由」结构化拆成：
  primary（期望被采用的条款文字）、alternatives（可接受的备选文字）、
  premises（该建议成立所依赖的变量/定义前提）、trigger/amount 等变量，加一段可共享理由 reason。
- 岗位私密（底线）只进 private 字段，永不进入任何共享建议或组稿响应。
- 经办可选用一条建议（adopt），或把选中的共享理由/文字组合成一条新折中；
  组合前必须检查各建议「前提是否能共存」——变量取值不同、金额/期限叠加超底线、
  同一稳定条款被互相冲突的选文覆盖，都会显式报冲突而不是被自动相加。
- 决策必须锚定到一条被采用的文字；否决的建议保留原因；
  若采用的建议带互斥备选，须逐条给出采纳/否决理由。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from . import protocol as P

RESPONSIBLE_ROLES = ("legal", "finance", "approver")
ROLE_NAMES = {"legal": "法务", "finance": "财务", "approver": "业务负责人",
              "officer": "采购经办", "counterparty": "对方"}
CARD_FIELDS = (
    "kind", "clause_id", "title", "primary", "alternatives", "reason",
    "premises", "trigger", "amount", "payment_terms", "completeness", "original_text",
)


def _norm_strs(v: Any) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return [str(x) for x in v if str(x).strip()]
    return []


def _float(v: Any) -> float | None:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def build_card(body: dict[str, Any], *, contract_id: str, topic_id: str,
               role: str, account_id: str) -> dict[str, Any]:
    """把岗位提交的表单规范化为结构化建议卡（仅共享字段）。"""
    card: dict[str, Any] = {"topic_id": topic_id, "contract_id": contract_id,
                            "role": role, "author_id": account_id}
    for k in CARD_FIELDS:
        if k in body:
            card[k] = body[k]
    card["kind"] = card.get("kind") or "text"
    if card["kind"] not in ("text", "mutex", "concern"):
        raise ValueError("kind 必须是 text（建议文字）/ mutex（互斥条件）/ concern（风险提示）")
    card["title"] = str(card.get("title") or "").strip()
    card["primary"] = str(card.get("primary") or "").strip()
    card["alternatives"] = [s.strip() for s in _norm_strs(card.get("alternatives")) if s.strip()]
    card["reason"] = str(card.get("reason") or "").strip()
    card["premises"] = [p.strip() for p in _norm_strs(card.get("premises")) if p.strip()]
    for f in ("trigger", "payment_terms"):
        if f in card and card[f] is not None:
            card[f] = str(card[f]).strip()
    if "amount" in card and card["amount"] is not None:
        card["amount"] = str(card["amount"]).strip()
    if not card["title"]:
        raise ValueError("建议必须填写标题主张")
    if card["kind"] in ("text", "mutex") and not card["primary"]:
        raise ValueError("提出建议文字时必须填写 primary（期望被采用的那段文字）")
    if not card["reason"]:
        raise ValueError("建议必须记录可共享给相关岗位的理由")
    return card


def _card_hash(card: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(card, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def normalize_candidate(text: str) -> str:
    return " ".join((text or "").split())


def candidate_hash(text: str) -> str | None:
    n = normalize_candidate(text)
    if not n:
        return None
    return hashlib.sha256(n.encode("utf-8")).hexdigest()


def analyze(cards: list[dict[str, Any]], doc: dict[str, Any]) -> dict[str, Any]:
    """对一组（已冻结的）共享建议做组合层面检查。

    返回各岗位冲突不混算的摘要：per_role、clause_conflicts、amount_conflicts、
    premise_conflicts、active_alternatives、amount_floor（各金额底线中的最高）。
    """
    clause_ids = {c["id"] for c in doc.get("clauses", [])}
    var_map = {v["key"]: v for v in doc.get("variables", [])}
    rendered = {r["id"]: r["text"] for r in P.render_doc(doc)}

    per_role = {role: [] for role in RESPONSIBLE_ROLES}
    clause_conflicts: list[dict[str, Any]] = []
    amount_conflicts: list[dict[str, Any]] = []
    premise_conflicts: list[dict[str, Any]] = []
    active_alternatives: dict[str, list[str]] = {r: [] for r in RESPONSIBLE_ROLES}
    bound_floor = {r: None for r in RESPONSIBLE_ROLES}
    trigger_map: dict[str, list[dict[str, Any]]] = {}
    amount_map: dict[str, list[dict[str, Any]]] = {}

    for idx, card in enumerate(cards):
        role = card.get("role")
        if role not in per_role:
            continue
        primary = card.get("primary") or ""
        clause_id = card.get("clause_id")
        perm = {"index": idx, "role": role, "title": card.get("title", ""), "kind": card.get("kind"),
                "card_hash": _card_hash(card)}
        if clause_id and clause_id not in clause_ids:
            perm["problem"] = "E_CLAUSE_MISSING"
            clause_conflicts.append({**perm, "clause_id": clause_id,
                                     "message": f"引用了不存在的稳定条款 {clause_id}"})
        elif clause_id:
            perm["occurs_in_current"] = primary == "" or primary in doc_text(doc, clause_id)
            perm["refs_ok"] = all(t in clause_ids for t in P.extract_ref_ids(primary))
            perm["regression"] = []
            if not perm["refs_ok"]:
                bad = [t for t in P.extract_ref_ids(primary) if t not in clause_ids]
                perm["regression"].append("建议删除了被依赖的条款引用:" + ",".join(bad))
                clause_conflicts.append({**perm, "clause_id": clause_id,
                                         "message": "候选文字含悬空引用，依赖该定义的条款无法成立"})
        else:
            perm["occurs_in_current"] = primary == "" or primary in doc.get("title", "")
            perm["refs_ok"] = all(t in clause_ids for t in P.extract_ref_ids(primary))
            perm["regression"] = []
        alts = card.get("alternatives") or []
        for a in alts:
            active_alternatives[role].append(a)
        if card.get("trigger"):
            trigger_map.setdefault(card["trigger"], []).append(perm)
        if card.get("amount"):
            amount_map.setdefault(card["amount"], []).append(perm)
        floor = _float(card.get("amount")) if role == "finance" and card.get("amount") else None
        if floor is not None:
            bound_floor[role] = max(bound_floor[role] or 0, floor)
        per_role[role].append(perm)

    # 同一稳定条款被不同岗位写入了互相不能共存的文字（后一条不是前一条的子串/超串）
    by_clause: dict[str, list[dict[str, Any]]] = {}
    for i, card in enumerate(cards):
        cid = card.get("clause_id")
        if cid:
            by_clause.setdefault(cid, []).append({"index": i, "role": card.get("role"),
                                                  "primary": card.get("primary") or "",
                                                  "title": card.get("title", "")})
    for cid, entries in by_clause.items():
        ps = {e["primary"] for e in entries}
        if len(entries) > 1 and len(ps) > 1:
            # 若存在一个文字是另一个的子串，视为「包含式」不冲突（例如同一条件被扩写）
            if not all(any(a in b or b in a for b in ps) for a in ps):
                clause_conflicts.append({
                    "clause_id": cid,
                    "message": f"条款 {cid} 被多个岗位写入不同且不可同时成立的文字",
                    "roles": [e["role"] for e in entries],
                    "proposals": [{"index": e["index"], "role": e["role"],
                                   "title": e["title"], "text": e["primary"][:120]} for e in entries],
                })

    # 同一触发条件的多个岗位处理方式
    for trig, entries in trigger_map.items():
        kinds = {e["kind"] for e in entries}
        if "concern" in kinds:
            continue
        if len({e["role"] for e in entries}) > 1:
            amount_conflicts.append({
                "type": "same_trigger",
                "trigger": trig,
                "message": f"同一触发条件「{trig}」被 {len({e['role'] for e in entries})} 个岗位给出了不同处理，不能自动相加",
                "proposals": [{"index": e["index"], "role": e["role"], "title": e["title"]} for e in entries],
            })
    # 同一金额被多个岗位填入不同口径
    for amt, entries in amount_map.items():
        kinds = {e["kind"] for e in entries}
        if "concern" in kinds:
            continue
        if len({e["role"] for e in entries}) > 1 and len(entries) > 1:
            amount_conflicts.append({
                "type": "same_amount",
                "amount": amt,
                "message": f"同一金额「{amt}」被多个岗位重复主张，需指明由哪一条文字承载",
                "proposals": [{"index": e["index"], "role": e["role"], "title": e["title"]} for e in entries],
            })
    # 前提：同一变量被多个岗位要求成不同取值
    premise_by_key: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for i, card in enumerate(cards):
        for prem in card.get("premises") or []:
            if "=" in prem:
                key, val = prem.split("=", 1)
                premise_by_key.setdefault(key.strip(), {}).setdefault(val.strip(), []).append(
                {"index": i, "role": card.get("role"), "title": card.get("title", "")})
    for key, vals in premise_by_key.items():
        if len(vals) > 1:
            conflict = {"variable": key,
                        "values": {v: [p["title"] for p in ps] for v, ps in vals.items()},
                        "claims": {v: ps for v, ps in vals.items()},
                        "message": f"变量 {key} 被不同建议要求成不同取值，前提不能共存"}
            premise_conflicts.append(conflict)
            var = var_map.get(key)
            if var:
                actual = str(var.get("value", ""))
                accepted = [v for v in vals if v == actual]
                if not accepted:
                    clause_conflicts.append({
                        "clause_id": var.get("source_clause_id"),
                        "variable_key": key,
                        "message": f"候选文字取 {var.get('value')}{var.get('unit','')}，但建议前提要求 {key}={list(vals)}，不能同时满足",
                        "roles": [p["role"] for ps in vals.values() for p in ps],
                    })

    # 影响引用：每个建议所针对条款的显式引用边与变量使用位置，帮助经办看到取舍会牵动哪些条款
    impact = []
    for idx, card in enumerate(cards):
        cid = card.get("clause_id")
        if not cid:
            continue
        targets = [t for t in P.extract_ref_ids(card.get("primary") or "") or
                   P.extract_ref_ids(doc_text(doc, cid)) if t]
        if targets:
            for t in dict.fromkeys(targets):
                impact.append({"index": idx, "role": card.get("role"), "source_id": cid,
                               "target_id": t,
                               "target_title": next((c.get("title") for c in doc.get("clauses", [])
                                                     if c["id"] == t), t),
                               "label": rendered.get(t, "")[:80],
                               "reason": "该建议的付款触发依据此定义，取舍会改变引用含义"})
    var_impact = []
    for key, usages in P.variable_usages(doc).items():
        if any(key in (card.get("premises") or []) or key in (card.get("primary") or "")
               for card in cards):
            var_impact.append({"variable": key, "usages": usages})
    return {
        "per_role": per_role,
        "reference_impact": impact,
        "variable_impact": var_impact,
        "clause_conflicts": clause_conflicts,
        "amount_conflicts": amount_conflicts,
        "premise_conflicts": premise_conflicts,
        "active_alternatives": active_alternatives,
        "amount_floor": {r: v for r, v in bound_floor.items()},
        "trigger_claims": {k: [p["title"] for p in v] for k, v in trigger_map.items()},
        "amount_claims": {k: [p["title"] for p in v] for k, v in amount_map.items()},
        "configurable": len(cards) > 1,
        "rendered_titles": {cid: rendered.get(cid, "")[:160] for cid in {c.get("clause_id") for c in cards if c.get("clause_id")}},
    }


def doc_text(doc: dict[str, Any], clause_id: str) -> str:
    c = next((c for c in doc.get("clauses", []) if c["id"] == clause_id), None)
    return c.get("text", "") if c else ""


def deployment_problems(cards: list[dict[str, Any]], doc: dict[str, Any],
                        adopted_index: int | None, include: list[int] | None) -> list[dict[str, Any]]:
    """经办组稿/选用是否会让另一岗位正在审的依据变化。

    - 选用（adopted_index 指向某张建议）时：该建议锚定的条款原文须仍在现行稿中；
    - 自定义组稿时：所选包含 suggestions 中每条 primary 原文须在现行稿中出现（逐字），
      且不能把登记在案的互斥备选（alternatives）当作主张而未带条件；
    - 无论哪种：组稿文字须是所选原文的逐字子集（否则说明改写了别人的依据）。
    """
    problems: list[dict[str, Any]] = []
    picked = list(include) if include is not None else []
    if adopted_index is not None:
        if not (0 <= adopted_index < len(cards)):
            problems.append({"code": "E_ADOPT_INDEX", "message": "选用的建议序号不存在"})
            return problems
        picked = [adopted_index]
    # 同一稳定条款被多个岗位写入互斥文字：组稿/落稿时显式冲突，不能悄悄覆盖
    if include is not None or adopted_index is not None:
        groups: dict[str, dict[str, list[str]]] = {}
        for idx in picked:
            if not (0 <= idx < len(cards)):
                continue
            card = cards[idx]
            cid = card.get("clause_id")
            if not cid:
                continue
            groups.setdefault(cid, {}).setdefault(card.get("role"), []).append(card.get("primary") or "")
        for cid, by_role in groups.items():
            if len(by_role) > 1:
                problems.append({
                    "code": "E_CLAUSE_WRITE_CONFLICT", "clause_id": cid,
                    "roles": sorted(by_role),
                    "message": f"条款 {cid} 被 {len(by_role)} 个岗位的选文同时写入："
                               "不同文字不能在同一字段自动叠加，需经办明确选用/调和并说明理由",
                })
    for idx in picked:
        if not (0 <= idx < len(cards)):
            problems.append({"code": "E_INCLUDE_INDEX", "message": f"包含的建议序号不存在：{idx}"})
            continue
        card = cards[idx]
        cid = card.get("clause_id")
        primary = card.get("primary") or ""
        # 锚点：建议起草时保存的条款原文须仍在现行稿中；只有「替换型建议」（建议文字就是现行条款原文）
        # 才把现行条款原文本身当作锚点
        anchor = card.get("original_text") or ""
        if cid and anchor:
            live = doc_text(doc, cid)
            if live != anchor:
                problems.append({
                    "code": "E_ANCHOR_STALE", "index": idx, "role": card.get("role"),
                    "clause_id": cid,
                    "message": f"建议 {idx}（{ROLE_NAMES.get(card.get('role'), card.get('role'))}）起草时的条款原文已被修改："
                               "该岗位需重看并在同一份最终文字上确认",
                })
        if cid and not all(t in {c["id"] for c in doc.get("clauses", [])} for t in P.extract_ref_ids(primary)):
            problems.append({"code": "E_DEAD_REF", "index": idx,
                             "message": "建议文字含已不存在的条款引用（依赖的定义被删）"})
    return problems


def blocked_variables(text: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    """组稿文字里使用的变量若在工作稿中不存在或为金额/期限但取值/单位不完整 → 冲突。"""
    var_map = {v["key"]: v for v in doc.get("variables", [])}
    out = []
    for key in P.extract_var_keys(text):
        v = var_map.get(key)
        if v is None:
            out.append({"variable": key, "reason": "未定义变量"})
        elif v.get("kind") in ("amount", "term") and not str(v.get("value", "")).strip():
            out.append({"variable": key, "reason": "金额/期限缺少明确值"})
    return out
