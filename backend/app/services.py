"""业务服务层：合同协商状态机与全部操作。

所有写操作使用显式事务；对外（对方模拟账号）可见的数据经过 shape_for_counterparty
塑形，legal_notes / review_rounds / 我方工作稿永不进入外部响应或文书包。
"""

from __future__ import annotations

import json
from typing import Any

from . import protocol as P
from . import topics as T
from .db import (
    INTERNAL_ROLES,
    ROLE_APPROVER,
    ROLE_COUNTER,
    ROLE_FINANCE,
    ROLE_LEGAL,
    ROLE_OFFICER,
    SIDE_BY_ROLE,
    add_fact,
    connect,
    new_id,
    now_iso,
    row_to_dict,
)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


# --------------------------------------------------------------------------- #
# 基础读取 / 权限
# --------------------------------------------------------------------------- #
def get_account(account_id: str | None) -> dict[str, Any]:
    if not account_id:
        raise ApiError(401, "NO_ACCOUNT", "缺少 X-Account-Id 请求头，请先选择测试账号登录")
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ApiError(401, "UNKNOWN_ACCOUNT", f"账号不存在：{account_id}")
    acc = dict(row)
    if acc.get("active", 1) == 0:
        who = acc.get("display_name") or acc.get("id")
        reason = acc.get("offboard_reason") or "已离岗"
        raise ApiError(403, "ACCOUNT_OFFBOARDED",
                       f"账号 {who}（{acc.get('role')}）已离岗，岗位权限已回收：{reason}。"
                       "所有既有建议与理由保留在岗位档案中，但本人不能再读取或提交。",
                       details={"account_id": acc["id"], "role": acc.get("role"),
                                "offboarded_at": acc.get("offboarded_at"), "reason": reason})
    return acc


def require_roles(actor: dict[str, Any], *roles: str) -> None:
    if actor.get("role") not in roles:
        raise ApiError(403, "FORBIDDEN_ROLE",
                       f"账号 {actor.get('display_name')}（{actor.get('role')}）无权执行该操作，需要角色：{', '.join(roles)}")


def get_contract_row(conn, contract_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM contracts WHERE id=?", (contract_id,)).fetchone()
    if row is None:
        raise ApiError(404, "CONTRACT_NOT_FOUND", f"合同不存在：{contract_id}")
    return dict(row)


def load_working_doc(conn, contract_id: str) -> dict[str, Any]:
    """从可编辑的 clauses/variables 行重建当前工作稿 Doc（规范结构）。"""
    crows = conn.execute(
        "SELECT id,title,text FROM clauses WHERE contract_id=? ORDER BY position, rowid",
        (contract_id,),
    ).fetchall()
    vrows = conn.execute(
        "SELECT key,label,kind,value,unit,source_clause_id FROM variables WHERE contract_id=? ORDER BY rowid",
        (contract_id,),
    ).fetchall()
    c = get_contract_row(conn, contract_id)
    return P.make_doc(
        title=c["title"], party_a=c["party_a"], party_b=c["party_b"],
        clauses=[dict(r) for r in crows],
        variables=[dict(r) for r in vrows],
    )


def load_snapshot_doc(conn, snapshot_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    row = conn.execute("SELECT * FROM snapshots WHERE id=?", (snapshot_id,)).fetchone()
    if row is None:
        raise ApiError(404, "SNAPSHOT_NOT_FOUND", f"确定稿快照不存在：{snapshot_id}")
    snap = dict(row)
    try:
        doc = json.loads(snap["doc_json"])
    except json.JSONDecodeError as exc:
        raise ApiError(500, "SNAPSHOT_CORRUPT", f"快照内容无法解析：{exc}")
    return snap, doc


def account_name_map(conn) -> dict[str, str]:
    return {r["id"]: r["display_name"] for r in conn.execute("SELECT id,display_name FROM accounts").fetchall()}


# --------------------------------------------------------------------------- #
# 种子（由 db.init_db 在空库时调用，复用同一连接）
# --------------------------------------------------------------------------- #
def _persist_doc_as_working(conn, contract_id: str, doc: dict[str, Any]) -> None:
    ts = now_iso()
    for i, c in enumerate(doc["clauses"]):
        conn.execute(
            "INSERT INTO clauses(id,contract_id,position,title,text,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (c["id"], contract_id, i, c["title"], c["text"], ts, ts),
        )
    for v in doc["variables"]:
        vid = new_id("var")
        conn.execute(
            "INSERT INTO variables(id,contract_id,key,label,kind,value,unit,source_clause_id,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (vid, contract_id, v["key"], v["label"], v["kind"], v["value"], v.get("unit", ""),
             v.get("source_clause_id"), ts, ts),
        )


def _insert_snapshot(conn, contract_id: str, *, side: str, author_id: str | None, kind: str,
                     doc: dict[str, Any], fmt: str | None = None, package_id: str | None = None,
                     parent_snapshot_id: str | None = None, round_no: int = 0, note: str = "") -> dict[str, Any]:
    seq_row = conn.execute("SELECT COALESCE(MAX(seq),0)+1 AS s FROM snapshots WHERE contract_id=?",
                           (contract_id,)).fetchone()
    sid = new_id("snap")
    ts = now_iso()
    conn.execute(
        "INSERT INTO snapshots(id,contract_id,seq,side,author_id,kind,format,doc_json,content_hash,"
        "package_id,parent_snapshot_id,round_no,note,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sid, contract_id, int(seq_row["s"]), side, author_id, kind, fmt,
         json.dumps(P._doc_core(doc), ensure_ascii=False), P.doc_hash(doc),
         package_id, parent_snapshot_id, round_no, note, ts),
    )
    row = conn.execute("SELECT * FROM snapshots WHERE id=?", (sid,)).fetchone()
    return dict(row)


def seed_story_contract(conn) -> str:
    ts = now_iso()
    cid = "ct_story_001"
    doc = P.story_doc()
    conn.execute(
        "INSERT INTO contracts(id,code,title,party_a,party_b,status,owner_id,base_snapshot_id,"
        "work_revision,demo_tag,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, "CT-2026-001", doc["title"], doc["party_a"], doc["party_b"], "drafting",
         "acc_officer", None, 1, None, ts, ts),
    )
    _persist_doc_as_working(conn, cid, doc)
    snap = _insert_snapshot(conn, cid, side="A", author_id="acc_officer", kind="seed", doc=doc,
                            note="初始示范稿（虚构商业约定）")
    conn.execute("UPDATE contracts SET base_snapshot_id=? WHERE id=?", (snap["id"], cid))
    conn.execute(
        "INSERT INTO legal_notes(id,contract_id,clause_id,author_id,risk_level,category,content,suggestion,"
        "status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("note_seed_legal_1", cid, "cl_breach", "acc_legal", "high", "定义与期限联动风险",
         "【内部私域】第5.1条的违约期限变量 breach_term（15日）与第1.1条“交付日”定义变量 delivery_date "
         "通过显式条款引用 ⟦r:cl_def⟧ 联动：对方若只把违约期限改长，同时替换交付日定义或其取值，"
         "违约金起算基准与解除权阈值会一起漂移。经办人若只盯红字一行，可能接受完全不同的义务。",
         "回稿对照时必须同时核对变量变更、定义条款内容差异与全部受影响引用/使用位置；"
         "对 delivery_date 的任何改动要求对方说明理由，并由业务批准人复核后再决定是否回稿。",
         "open", ts, ts),
    )
    conn.execute(
        "INSERT INTO inbox_state(contract_id,recipient_side,current_snapshot_id,baseline_hash,cleared,updated_at) "
        "VALUES (?,?,?,?,?,?)",
        (cid, "B", None, None, 0, ts),
    )
    add_fact(conn, cid, "contract_seeded", account_id="acc_officer", side="A",
             detail={"template": "story", "clauses": len(doc["clauses"]),
                     "variables": len(doc["variables"])}, created_at=ts)
    add_fact(conn, cid, "legal_note_added", account_id="acc_legal", side="A",
             detail={"note_id": "note_seed_legal_1", "clause_id": "cl_breach", "risk": "high"},
             created_at=ts)
    return cid


# --------------------------------------------------------------------------- #
# 合同列表 / 详情（角色塑形）
# --------------------------------------------------------------------------- #
def _readiness(conn, cid: str) -> dict[str, Any]:
    latest = conn.execute(
        "SELECT * FROM snapshots WHERE contract_id=? ORDER BY seq DESC LIMIT 1", (cid,)).fetchone()
    if latest is None:
        return {"ready": False, "hash": None, "latest_snapshot_id": None,
                "a": None, "b": None}
    h = latest["content_hash"]
    a = conn.execute(
        "SELECT * FROM acceptances WHERE contract_id=? AND side='A' AND content_hash=? "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (cid, h)).fetchone()
    b = conn.execute(
        "SELECT * FROM acceptances WHERE contract_id=? AND side='B' AND content_hash=? "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (cid, h)).fetchone()
    names = account_name_map(conn)

    def acc(r):
        if r is None:
            return None
        d = dict(r)
        d["account_name"] = names.get(d["account_id"], d["account_id"])
        return d

    return {"ready": bool(a and b), "hash": h, "latest_snapshot_id": latest["id"],
            "latest_seq": latest["seq"], "a": acc(a), "b": acc(b)}


_EXTERNAL_FACT_KINDS = {
    "contract_seeded", "contract_created", "package_sent", "package_applied",
    "counter_reply_sent", "package_rejected", "acceptance_recorded",
    "proposal_withdrawn", "contract_exited", "baseline_cleared",
    "baseline_supplement_request", "contract_finalized", "negotiation_reopened",
    "package_downloaded", "topic_candidate_issued", "topic_scoped_approval_attempt",
}


def timeline(conn, cid: str, actor: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM facts WHERE contract_id=? ORDER BY seq", (cid,)).fetchall()
    names = account_name_map(conn)
    out = []
    for r in rows:
        d = dict(r)
        if actor is not None and actor["role"] == ROLE_COUNTER and d["kind"] not in _EXTERNAL_FACT_KINDS:
            continue
        try:
            d["detail"] = json.loads(d["detail_json"])
        except json.JSONDecodeError:
            d["detail"] = {}
        d.pop("detail_json", None)
        d["account_name"] = names.get(d.get("account_id"), "") if d.get("account_id") else ""
        out.append(d)
    return out


def _package_brief(conn, p: dict[str, Any]) -> dict[str, Any]:
    try:
        payload = json.loads(p["payload_json"])
    except json.JSONDecodeError:
        payload = {}
    return {
        "id": p["id"], "contract_id": p["contract_id"], "direction": p["direction"],
        "sender_side": p["sender_side"], "recipient_side": p["recipient_side"],
        "format": p["format"], "round_no": p["round_no"], "status": p["status"],
        "summary": p["summary"], "created_at": p["created_at"],
        "payload_hash": p["payload_hash"],
        "baseline_hash": p["baseline_hash"], "result_hash": p["result_hash"],
        "applied_snapshot_id": p["applied_snapshot_id"], "applied_at": p["applied_at"],
        "withdrawn_at": p["withdrawn_at"],
        "payload_stats": {
            "clause_count": payload.get("clause_count"),
            "clause_text_chars": payload.get("clause_text_chars"),
            "op_count": payload.get("op_count"),
            "ops_text_chars": payload.get("ops_text_chars"),
            "payload_chars": P.package_payload_chars(payload) if payload else None,
        },
        "note": payload.get("note", ""),
    }


def list_contracts(actor: dict[str, Any]) -> list[dict[str, Any]]:
    conn = connect()
    try:
        rows = conn.execute("SELECT * FROM contracts ORDER BY created_at DESC, rowid DESC").fetchall()
        out = []
        for r in rows:
            c = dict(r)
            rd = _readiness(conn, c["id"])
            pkg_count = conn.execute("SELECT COUNT(*) n FROM packages WHERE contract_id=?",
                                     (c["id"],)).fetchone()["n"]
            inbound_unread = 0
            if actor["role"] == ROLE_COUNTER:
                inbound_unread = conn.execute(
                    "SELECT COUNT(*) n FROM packages WHERE contract_id=? AND direction='outbound' "
                    "AND status='sent'", (c["id"],)).fetchone()["n"]
            else:
                inbound_unread = conn.execute(
                    "SELECT COUNT(*) n FROM packages WHERE contract_id=? AND direction='inbound' "
                    "AND status='sent'", (c["id"],)).fetchone()["n"]
            out.append({
                "id": c["id"], "code": c["code"], "title": c["title"],
                "party_a": c["party_a"], "party_b": c["party_b"], "status": c["status"],
                "demo_tag": c["demo_tag"], "work_revision": c["work_revision"],
                "created_at": c["created_at"], "updated_at": c["updated_at"],
                "package_count": pkg_count, "unread_count": inbound_unread,
                "readiness_ready": rd["ready"], "current_hash": (rd["hash"] or "")[:12],
            })
        return out
    finally:
        conn.close()


def contract_detail(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    conn = connect()
    try:
        c = get_contract_row(conn, cid)
        readiness = _readiness(conn, cid)
        tl = timeline(conn, cid, actor)
        if actor["role"] == ROLE_COUNTER:
            inbox = conn.execute("SELECT * FROM inbox_state WHERE contract_id=?", (cid,)).fetchone()
            pkgs = [_package_brief(conn, dict(r)) for r in conn.execute(
                "SELECT * FROM packages WHERE contract_id=? AND direction='outbound' ORDER BY created_at",
                (cid,)).fetchall()]
            return {
                "view": "counterparty",
                "contract": {k: c[k] for k in ("id", "code", "title", "party_a", "party_b",
                                                "status", "created_at", "updated_at")},
                "readiness": readiness,
                "inbox": dict(inbox) if inbox else {"contract_id": cid, "cleared": 0,
                                                    "current_snapshot_id": None, "baseline_hash": None},
                "packages": pkgs,
                "timeline": tl,
                "external_notice": "对方模拟端仅可见交换文书与接受/拒绝事实；我方内部备注与审核记录不可见。",
            }
        clauses = [dict(r) for r in conn.execute(
            "SELECT * FROM clauses WHERE contract_id=? ORDER BY position, rowid", (cid,)).fetchall()]
        variables = [dict(r) for r in conn.execute(
            "SELECT * FROM variables WHERE contract_id=? ORDER BY rowid", (cid,)).fetchall()]
        notes = []
        names = account_name_map(conn)
        for r in conn.execute("SELECT * FROM legal_notes WHERE contract_id=? ORDER BY created_at",
                              (cid,)).fetchall():
            n = dict(r)
            n["author_name"] = names.get(n["author_id"], n["author_id"])
            notes.append(n)
        reviews = []
        for r in conn.execute("SELECT * FROM review_rounds WHERE contract_id=? ORDER BY seq",
                              (cid,)).fetchall():
            rv = dict(r)
            rv["submitted_by_name"] = names.get(rv["submitted_by"], rv["submitted_by"])
            rv["legal_by_name"] = names.get(rv.get("legal_by"), "") if rv.get("legal_by") else ""
            rv["decision_by_name"] = names.get(rv.get("decision_by"), "") if rv.get("decision_by") else ""
            reviews.append(rv)
        inbox = conn.execute("SELECT * FROM inbox_state WHERE contract_id=?", (cid,)).fetchone()
        supplement = conn.execute(
            "SELECT COUNT(*) n FROM facts WHERE contract_id=? AND kind='baseline_supplement_request'",
            (cid,)).fetchone()["n"]
        final = conn.execute("SELECT id,content_hash,finalized_at,a_acceptance_id,b_acceptance_id "
                             "FROM final_contracts WHERE contract_id=?", (cid,)).fetchone()
        inbound = [_package_brief(conn, dict(r)) for r in conn.execute(
            "SELECT * FROM packages WHERE contract_id=? AND direction='inbound' ORDER BY created_at",
            (cid,)).fetchall()]
        outbound = [_package_brief(conn, dict(r)) for r in conn.execute(
            "SELECT * FROM packages WHERE contract_id=? AND direction='outbound' ORDER BY created_at",
            (cid,)).fetchall()]
        return {
            "view": "internal",
            "contract": c,
            "clauses": clauses,
            "variables": variables,
            "notes": notes,
            "review_rounds": reviews,
            "readiness": readiness,
            "timeline": tl,
            "inbox": dict(inbox) if inbox else None,
            "supplement_requested": supplement > 0,
            "final": dict(final) if final else None,
            "inbound_packages": inbound,
            "outbound_packages": outbound,
        }
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 创建合同
# --------------------------------------------------------------------------- #
def create_contract(actor: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER, ROLE_APPROVER)
    template = body.get("template", "story")
    cid = new_id("ct")
    ts = now_iso()
    if template == "story":
        doc = P.story_doc()
        title = body.get("title") or P.STORY_TITLE
        party_a, party_b = P.STORY_PARTY_A, P.STORY_PARTY_B
    elif template == "negotiation":
        doc = P.negotiation_doc()
        title = body.get("title") or P.NEGOTIATION_TITLE
        party_a, party_b = P.STORY_PARTY_A, P.STORY_PARTY_B
    elif template == "scale100":
        doc = P.scale_doc(100)
        title = body.get("title") or "百条规模协商合同（100条×100字）"
        party_a, party_b = P.STORY_PARTY_A, P.STORY_PARTY_B
    else:
        doc = P.make_doc(title=body.get("title") or "新建设工程合同（空白稿）",
                         party_a=body.get("party_a", P.STORY_PARTY_A),
                         party_b=body.get("party_b", P.STORY_PARTY_B), clauses=[], variables=[])
        title, party_a, party_b = doc["title"], doc["party_a"], doc["party_b"]
    code = body.get("code") or f"CT-{uuid_hex(8).upper()}"
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO contracts(id,code,title,party_a,party_b,status,owner_id,base_snapshot_id,"
            "work_revision,demo_tag,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, code, title, party_a, party_b, "drafting", actor["id"], None, 1,
             body.get("demo_tag"), ts, ts),
        )
        _persist_doc_as_working(conn, cid, doc)
        snap = _insert_snapshot(conn, cid, side="A", author_id=actor["id"], kind="seed", doc=doc,
                                note="创建时初始稿")
        conn.execute("UPDATE contracts SET base_snapshot_id=? WHERE id=?", (snap["id"], cid))
        conn.execute(
            "INSERT INTO inbox_state(contract_id,recipient_side,current_snapshot_id,baseline_hash,cleared,updated_at) "
            "VALUES (?,?,?,?,?,?)", (cid, "B", None, None, 0, ts))
        add_fact(conn, cid, "contract_created", account_id=actor["id"], side="A",
                 detail={"template": template, "code": code, "clauses": len(doc["clauses"]),
                         "variables": len(doc["variables"])}, created_at=ts)
        if template == "negotiation":
            open_topic_with_seeds(conn, cid, actor)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return contract_detail(actor, cid)


def uuid_hex(n: int = 8) -> str:
    import uuid
    return uuid.uuid4().hex[:n]


def reset_demo_data() -> dict[str, int]:
    conn = connect()
    try:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM contracts WHERE demo_tag IS NOT NULL").fetchall()]
        for cid in ids:
            topic_ids = [r["id"] for r in conn.execute(
                "SELECT id FROM topics WHERE contract_id=?", (cid,)).fetchall()]
            for tid in topic_ids:
                for table in ("topic_proposals", "topic_confirmations", "topic_clock_events"):
                    conn.execute(f"DELETE FROM {table} WHERE topic_id=?", (tid,))
                conn.execute("DELETE FROM topics WHERE id=?", (tid,))
            for table, col in (("clauses", "contract_id"), ("variables", "contract_id"),
                               ("legal_notes", "contract_id"), ("review_rounds", "contract_id"),
                               ("snapshots", "contract_id"), ("packages", "contract_id"),
                               ("acceptances", "contract_id"), ("rejections", "contract_id"),
                               ("facts", "contract_id"), ("inbox_state", "contract_id"),
                               ("final_contracts", "contract_id"), ("topics", "contract_id")):
                conn.execute(f"DELETE FROM {table} WHERE {col}=?", (cid,))
            conn.execute("DELETE FROM contracts WHERE id=?", (cid,))
        conn.commit()
        return {"deleted_contracts": len(ids)}
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 工作稿编辑（经办）
# --------------------------------------------------------------------------- #
def _mutate_contract(conn, cid: str) -> dict[str, Any]:
    c = get_contract_row(conn, cid)
    if c["status"] == "terminated":
        raise ApiError(409, "CONTRACT_TERMINATED", "合同已退出/终止，所有编辑被冻结")
    if c["status"] == "finalized":
        raise ApiError(409, "CONTRACT_FINALIZED", "合同已定稿；如需修改请另开协商（新建轮次）")
    conn.execute("UPDATE contracts SET work_revision=work_revision+1, updated_at=? WHERE id=?",
                 (now_iso(), cid))
    return get_contract_row(conn, cid)


def add_clause(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    title = (body.get("title") or "").strip()
    text = body.get("text") or ""
    if not title:
        raise ApiError(422, "VALIDATION", "条款标题不能为空")
    clid = body.get("id") or new_id("cl")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = _mutate_contract(conn, cid)
        exists = conn.execute("SELECT 1 FROM clauses WHERE contract_id=? AND id=?", (cid, clid)).fetchone()
        if exists:
            raise ApiError(409, "CLAUSE_ID_EXISTS", f"稳定条款 id 已存在：{clid}")
        max_pos = conn.execute("SELECT COALESCE(MAX(position),-1)+1 p FROM clauses WHERE contract_id=?",
                               (cid,)).fetchone()["p"]
        at = body.get("at_index")
        if at is None and body.get("after_id"):
            row = conn.execute("SELECT position FROM clauses WHERE contract_id=? AND id=?",
                               (cid, body["after_id"])).fetchone()
            at = (row["position"] + 1) if row else max_pos
        position = int(at) if at is not None else max_pos
        conn.execute("UPDATE clauses SET position=position+1 WHERE contract_id=? AND position>=?",
                     (cid, position))
        ts = now_iso()
        conn.execute(
            "INSERT INTO clauses(id,contract_id,position,title,text,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?)", (clid, cid, position, title, text, ts, ts))
        add_fact(conn, cid, "clause_added", account_id=actor["id"], side="A",
                 detail={"clause_id": clid, "title": title, "position": position})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return contract_detail(actor, cid)


def update_clause(actor: dict[str, Any], cid: str, clid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM clauses WHERE contract_id=? AND id=?", (cid, clid)).fetchone()
        if row is None:
            raise ApiError(404, "CLAUSE_NOT_FOUND", f"合同 {cid} 内不存在稳定条款 {clid}")
        conn.execute("BEGIN IMMEDIATE")
        _mutate_contract(conn, cid)
        title = body.get("title", row["title"])
        text = body.get("text", row["text"])
        conn.execute("UPDATE clauses SET title=?, text=?, updated_at=? WHERE contract_id=? AND id=?",
                     (title, text, now_iso(), cid, clid))
        # 改字/改定义：引用它的议题重核；互不相干议题不无故取消
        rerun = _recheck_after_contract_change(conn, cid, clid, title, text)
        add_fact(conn, cid, "clause_updated", account_id=actor["id"], side="A",
                 detail={"clause_id": clid, "title": title, "topics_need_rerun": rerun})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return contract_detail(actor, cid)


def reorder_clauses(actor: dict[str, Any], cid: str, ordered_ids: list[str]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _mutate_contract(conn, cid)
        rows = conn.execute("SELECT id FROM clauses WHERE contract_id=?", (cid,)).fetchall()
        current = [r["id"] for r in rows]
        if sorted(ordered_ids) != sorted(current):
            raise ApiError(422, "REORDER_SET_MISMATCH",
                           "重排顺序包含的条款集合与当前条款不一致（不能丢失或新增 id）",
                           details={"current": current, "requested": ordered_ids})
        for i, clid in enumerate(ordered_ids):
            conn.execute("UPDATE clauses SET position=?, updated_at=? WHERE contract_id=? AND id=?",
                         (i, now_iso(), cid, clid))
        add_fact(conn, cid, "clauses_reordered", account_id=actor["id"], side="A",
                 detail={"ordered_ids": ordered_ids})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return contract_detail(actor, cid)


def move_clause(actor: dict[str, Any], cid: str, clid: str, direction: str) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        row = conn.execute("SELECT id,position FROM clauses WHERE contract_id=? AND id=?",
                           (cid, clid)).fetchone()
        if row is None:
            raise ApiError(404, "CLAUSE_NOT_FOUND", f"合同 {cid} 内不存在稳定条款 {clid}")
        rows = conn.execute("SELECT id FROM clauses WHERE contract_id=? ORDER BY position", (cid,)).fetchall()
        ids = [r["id"] for r in rows]
        i = ids.index(clid)
        j = i - 1 if direction == "up" else i + 1
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
        conn.close()
        return reorder_clauses(actor, cid, ids)
    finally:
        conn.close()


def delete_clause(actor: dict[str, Any], cid: str, clid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM clauses WHERE contract_id=? AND id=?", (cid, clid)).fetchone()
        if row is None:
            raise ApiError(404, "CLAUSE_NOT_FOUND", f"合同 {cid} 内不存在稳定条款 {clid}")
        conn.execute("BEGIN IMMEDIATE")
        _mutate_contract(conn, cid)
        conn.execute("DELETE FROM clauses WHERE contract_id=? AND id=?", (cid, clid))
        # 位置紧凑化
        rows = conn.execute("SELECT id FROM clauses WHERE contract_id=? ORDER BY position", (cid,)).fetchall()
        for i, r in enumerate(rows):
            conn.execute("UPDATE clauses SET position=? WHERE contract_id=? AND id=?", (i, cid, r["id"]))
        rerun = _recheck_after_contract_change(conn, cid, clid, None, None)
        add_fact(conn, cid, "clause_deleted", account_id=actor["id"], side="A",
                 detail={"clause_id": clid, "title": row["title"],
                         "note": "删除后若仍有 ⟦r:id⟧ 标记将形成悬空引用，发送校验会阻断",
                         "topics_need_rerun": rerun})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return contract_detail(actor, cid)


def upsert_variable(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    key = (body.get("key") or "").strip()
    if not key:
        raise ApiError(422, "VALIDATION", "变量 key 不能为空")
    kind = body.get("kind", "text")
    if kind in ("amount", "term") and not str(body.get("value", "")).strip():
        raise ApiError(422, "VALIDATION", f"{kind} 变量必须有明确值")
    if kind in ("amount", "term") and not str(body.get("unit", "")).strip():
        raise ApiError(422, "VALIDATION", f"{kind} 变量必须有明确单位")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _mutate_contract(conn, cid)
        existing = conn.execute("SELECT * FROM variables WHERE contract_id=? AND key=?", (cid, key)).fetchone()
        ts = now_iso()
        if existing:
            conn.execute(
                "UPDATE variables SET label=?,kind=?,value=?,unit=?,source_clause_id=?,updated_at=? "
                "WHERE contract_id=? AND key=?",
                (body.get("label", existing["label"]), kind, str(body.get("value", existing["value"])),
                 body.get("unit", existing["unit"]), body.get("source_clause_id", existing["source_clause_id"]),
                 ts, cid, key))
            vid = existing["id"]
        else:
            vid = new_id("var")
            conn.execute(
                "INSERT INTO variables(id,contract_id,key,label,kind,value,unit,source_clause_id,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (vid, cid, key, body.get("label", key), kind, str(body.get("value", "")),
                 body.get("unit", ""), body.get("source_clause_id"), ts, ts))
        add_fact(conn, cid, "variable_upserted", account_id=actor["id"], side="A",
                 detail={"variable_key": key, "kind": kind, "value": body.get("value"),
                         "unit": body.get("unit", "")})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return contract_detail(actor, cid)


def update_variable(actor: dict[str, Any], vid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM variables WHERE id=?", (vid,)).fetchone()
        if row is None:
            raise ApiError(404, "VARIABLE_NOT_FOUND", vid)
        cid = row["contract_id"]
        conn.execute("BEGIN IMMEDIATE")
        _mutate_contract(conn, cid)
        conn.execute(
            "UPDATE variables SET label=COALESCE(?,label), kind=COALESCE(?,kind), "
            "value=COALESCE(?,value), unit=COALESCE(?,unit), source_clause_id=COALESCE(?,source_clause_id), "
            "updated_at=? WHERE id=?",
            (body.get("label"), body.get("kind"),
             str(body["value"]) if "value" in body else None,
             body.get("unit"), body.get("source_clause_id"), now_iso(), vid))
        add_fact(conn, cid, "variable_updated", account_id=actor["id"], side="A",
                 detail={"variable_key": row["key"], "changes": {k: body[k] for k in body}})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return contract_detail(actor, cid)


def delete_variable(actor: dict[str, Any], vid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM variables WHERE id=?", (vid,)).fetchone()
        if row is None:
            raise ApiError(404, "VARIABLE_NOT_FOUND", vid)
        cid = row["contract_id"]
        conn.execute("BEGIN IMMEDIATE")
        _mutate_contract(conn, cid)
        conn.execute("DELETE FROM variables WHERE id=?", (vid,))
        add_fact(conn, cid, "variable_deleted", account_id=actor["id"], side="A",
                 detail={"variable_key": row["key"]})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return contract_detail(actor, cid)


# --------------------------------------------------------------------------- #
# 校验 / 差异 / 引用图
# --------------------------------------------------------------------------- #
def validation_report(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    conn = connect()
    try:
        get_contract_row(conn, cid)
        doc = load_working_doc(conn, cid)
        problems = P.validate_doc(doc)
        edges = P.reference_edges(doc)
        usages = P.variable_usages(doc)
        no_map = P.clause_number_map(doc)
        clauses_view = P.render_doc(doc)
        return {
            "valid": not P.has_blocking_problem(problems),
            "problems": problems,
            "edges": edges,
            "variable_usages": usages,
            "clause_numbers": no_map,
            "rendered_clauses": clauses_view,
            "doc_hash": P.doc_hash(doc),
            "clause_text_chars": sum(len(c["text"]) for c in doc["clauses"]),
        }
    finally:
        conn.close()


def working_diff(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    conn = connect()
    try:
        c = get_contract_row(conn, cid)
        current = load_working_doc(conn, cid)
        base_doc = None
        if c["base_snapshot_id"]:
            _, base_doc = load_snapshot_doc(conn, c["base_snapshot_id"])
        if base_doc is None:
            base_doc = P.make_doc(title=c["title"], party_a=c["party_a"], party_b=c["party_b"],
                                  clauses=[], variables=[])
        report = P.diff_docs(base_doc, current)
        report["base_snapshot_id"] = c["base_snapshot_id"]
        report["base_hash"] = P.doc_hash(base_doc)
        report["current_hash"] = P.doc_hash(current)
        return report
    finally:
        conn.close()


def snapshot_detail(actor: dict[str, Any], sid: str) -> dict[str, Any]:
    conn = connect()
    try:
        snap, doc = load_snapshot_doc(conn, sid)
        rendered = P.render_doc(doc)
        return {"snapshot": snap, "doc": doc, "rendered": rendered,
                "verification": {"hash_match": P.doc_hash(doc) == snap["content_hash"],
                                 "problems": P.validate_doc(doc)}}
    finally:
        conn.close()


def list_snapshots(actor: dict[str, Any], cid: str) -> list[dict[str, Any]]:
    conn = connect()
    try:
        names = account_name_map(conn)
        out = []
        for r in conn.execute("SELECT * FROM snapshots WHERE contract_id=? ORDER BY seq", (cid,)).fetchall():
            d = dict(r)
            d["author_name"] = names.get(d.get("author_id"), "") if d.get("author_id") else ""
            d["clause_count"] = len(json.loads(d["doc_json"]).get("clauses", []))
            out.append(d)
        return out
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 内部审核：提交 -> 法务意见/清理 -> 业务批准
# --------------------------------------------------------------------------- #
def submit_review(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        if c["status"] in ("terminated", "finalized"):
            raise ApiError(409, "CONTRACT_NOT_EDITABLE", f"合同状态 {c['status']} 不能提交审核")
        doc = load_working_doc(conn, cid)
        problems = P.validate_doc(doc)
        if P.has_blocking_problem(problems):
            raise ApiError(422, "INTEGRITY_BLOCKED",
                           "工作稿存在悬空引用/缺失变量等阻断问题，不能提交审核",
                           details={"problems": problems})
        seq = conn.execute("SELECT COALESCE(MAX(seq),0)+1 s FROM review_rounds WHERE contract_id=?",
                           (cid,)).fetchone()["s"]
        rid = new_id("review")
        ts = now_iso()
        conn.execute(
            "INSERT INTO review_rounds(id,contract_id,seq,submitted_by,submitted_at,work_revision,work_hash,"
            "legal_status,decision) VALUES (?,?,?,?,?,?,?,?,?)",
            (rid, cid, seq, actor["id"], ts, c["work_revision"], P.doc_hash(doc),
             "pending", "pending"))
        add_fact(conn, cid, "review_submitted", account_id=actor["id"], side="A",
                 detail={"review_id": rid, "seq": seq, "work_revision": c["work_revision"],
                         "work_hash": P.doc_hash(doc)[:12]}, created_at=ts)
        conn.commit()
        return {"review_id": rid, "seq": seq, "work_hash": P.doc_hash(doc), "status": "pending"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def add_legal_note(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_LEGAL)
    content = (body.get("content") or "").strip()
    if not content:
        raise ApiError(422, "VALIDATION", "法务备注内容不能为空")
    conn = connect()
    try:
        get_contract_row(conn, cid)
        nid = new_id("note")
        ts = now_iso()
        conn.execute(
            "INSERT INTO legal_notes(id,contract_id,clause_id,author_id,risk_level,category,content,suggestion,"
            "status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (nid, cid, body.get("clause_id"), actor["id"], body.get("risk_level", "medium"),
             body.get("category", "通用风险"), content, body.get("suggestion", ""),
             body.get("status", "open"), ts, ts))
        add_fact(conn, cid, "legal_note_added", account_id=actor["id"], side="A",
                 detail={"note_id": nid, "clause_id": body.get("clause_id"),
                         "risk": body.get("risk_level", "medium")}, created_at=ts)
        conn.commit()
        return {"note_id": nid}
    finally:
        conn.close()


def update_legal_note(actor: dict[str, Any], nid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_LEGAL)
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM legal_notes WHERE id=?", (nid,)).fetchone()
        if row is None:
            raise ApiError(404, "NOTE_NOT_FOUND", nid)
        conn.execute("UPDATE legal_notes SET status=COALESCE(?,status), updated_at=? WHERE id=?",
                     (body.get("status"), now_iso(), nid))
        conn.commit()
        return {"note_id": nid, "status": body.get("status", row["status"])}
    finally:
        conn.close()


def legal_decide(actor: dict[str, Any], rid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_LEGAL)
    decision = body.get("decision")
    if decision not in ("clear", "flag"):
        raise ApiError(422, "VALIDATION", "法务结论必须是 clear（风险已清）或 flag（保留风险提示）")
    if body.get("scope", {}).get("topic_id") if isinstance(body.get("scope"), dict) else body.get("topic_id"):
        tid = body.get("scope", {}).get("topic_id") if isinstance(body.get("scope"), dict) else body.get("topic_id")
        _check_topic_scope(actor, tid, clone=True)
    conn = connect()
    try:
        rv = conn.execute("SELECT * FROM review_rounds WHERE id=?", (rid,)).fetchone()
        if rv is None:
            raise ApiError(404, "REVIEW_NOT_FOUND", rid)
        ts = now_iso()
        conn.execute(
            "UPDATE review_rounds SET legal_status=?, legal_by=?, legal_at=?, legal_comment=? WHERE id=?",
            ("cleared" if decision == "clear" else "flagged", actor["id"], ts,
             body.get("comment", ""), rid))
        add_fact(conn, rv["contract_id"], "legal_decided", account_id=actor["id"], side="A",
                 detail={"review_id": rid, "decision": decision})
        conn.commit()
        return {"review_id": rid, "legal_status": "cleared" if decision == "clear" else "flagged"}
    finally:
        conn.close()


def approve_review(actor: dict[str, Any], rid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_APPROVER)
    decision = body.get("decision", "approved")
    if decision not in ("approved", "changes_requested"):
        raise ApiError(422, "VALIDATION", "批准结论必须是 approved 或 changes_requested")
    if decision == "approved":
        scope = body.get("scope")
        if isinstance(scope, dict) and scope.get("topic_id"):
            _check_topic_scope(actor, scope["topic_id"], clone=False)
        elif body.get("topic_id"):
            _check_topic_scope(actor, body["topic_id"], clone=False)
    conn = connect()
    try:
        rv = conn.execute("SELECT * FROM review_rounds WHERE id=?", (rid,)).fetchone()
        if rv is None:
            raise ApiError(404, "REVIEW_NOT_FOUND", rid)
        ts = now_iso()
        conn.execute(
            "UPDATE review_rounds SET decision=?, decision_by=?, decision_at=?, decision_comment=? WHERE id=?",
            (decision, actor["id"], ts, body.get("comment", ""), rid))
        add_fact(conn, rv["contract_id"],
                 "review_approved" if decision == "approved" else "review_changes_requested",
                 account_id=actor["id"], side="A", detail={"review_id": rid, "comment": body.get("comment", "")},
                 created_at=ts)
        conn.commit()
        return {"review_id": rid, "decision": decision}
    finally:
        conn.close()


def _approved_for_current(conn, c: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any] | None:
    """当前工作代次 + 当前内容哈希是否存在业务批准。"""
    h = P.doc_hash(doc)
    rows = conn.execute(
        "SELECT * FROM review_rounds WHERE contract_id=? AND decision='approved' "
        "AND work_revision=? AND work_hash=? ORDER BY decision_at DESC, rowid DESC",
        (c["id"], c["work_revision"], h)).fetchall()
    return dict(rows[0]) if rows else None


# --------------------------------------------------------------------------- #
# 发包：我方 -> 对方（整稿 / 变更包），乐观锁防两人同时出正式版本
# --------------------------------------------------------------------------- #
def issue_package(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER, ROLE_APPROVER)
    fmt = body.get("format", "full")
    if fmt not in ("full", "delta"):
        raise ApiError(422, "BAD_FORMAT", "format 必须是 full（整稿）或 delta（变更包）")
    base_revision = body.get("base_revision")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        if c["status"] == "terminated":
            raise ApiError(409, "CONTRACT_TERMINATED", "合同已退出，不能再发送正式稿")
        if c["status"] == "finalized":
            raise ApiError(409, "CONTRACT_FINALIZED", "合同已定稿；改动请另开协商轮次")
        if base_revision is not None and int(base_revision) != int(c["work_revision"]):
            raise ApiError(409, "WORK_REVISION_CONFLICT",
                           f"工作稿已被另一会话修改/出具（当前代次 {c['work_revision']}，"
                           f"你持有的是 {base_revision}）。请刷新页面、对照最新稿后再出具正式版本。",
                           details={"current_revision": c["work_revision"],
                                    "base_revision": base_revision})
        doc = load_working_doc(conn, cid)
        problems = P.validate_doc(doc)
        if P.has_blocking_problem(problems):
            raise ApiError(422, "INTEGRITY_BLOCKED",
                           "文书完整性校验未通过：存在悬空引用/缺失变量/金额期限无单位等问题，"
                           "请先解决引用或补全变量，本稿不能生效发送",
                           details={"problems": problems})
        approval = _approved_for_current(conn, c, doc)
        if approval is None:
            raise ApiError(403, "APPROVAL_REQUIRED",
                           "当前工作稿尚未通过业务批准人批准（或批准后内容又被修改）。"
                           "请依次完成：经办提交审核 → 法务记录风险 → 业务批准人批准。",
                           details={"work_revision": c["work_revision"], "work_hash": P.doc_hash(doc)[:12]})

        round_no = int(conn.execute(
            "SELECT COALESCE(MAX(round_no),0)+1 r FROM packages WHERE contract_id=?", (cid,)).fetchone()["r"])
        pid = new_id("pkg")
        ts = now_iso()
        note = body.get("note", "") or ""

        baseline_doc = None
        baseline_snap = None
        if fmt == "delta":
            inbox = conn.execute("SELECT * FROM inbox_state WHERE contract_id=?", (cid,)).fetchone()
            if inbox is None or inbox["cleared"] == 1 or not inbox["current_snapshot_id"]:
                raise ApiError(409, "BASELINE_MISSING",
                               "对方收件端当前没有可对齐的基线完整稿（基线缺失或已被清除）。"
                               "变更包必须以双方已有基线为前提，请改发 full 整稿（自足 10000 字级完整稿）补全基线。",
                               details={"action": "send_full_instead"})
            baseline_snap, baseline_doc = load_snapshot_doc(conn, inbox["current_snapshot_id"])
            if baseline_snap["content_hash"] != inbox["baseline_hash"]:
                raise ApiError(409, "BASELINE_CORRUPT", "收件基线哈希不一致，请先补送整稿")
            pkg = P.build_delta_package(
                package_id=pid, contract_id=cid, round_no=round_no, sender_side="A",
                base_doc=baseline_doc, new_doc=doc, created_at=ts, note=note)
            summary = (f"变更包 R{round_no}：{pkg['op_count']} 个稳定条款/变量操作，"
                       f"携带改文 {pkg['ops_text_chars']} 字；基线 {pkg['baseline']['content_hash'][:10]}…")
        else:
            pkg = P.build_full_package(
                package_id=pid, contract_id=cid, round_no=round_no, sender_side="A",
                doc=doc, created_at=ts, note=note)
            summary = (f"整稿 R{round_no}：{pkg['clause_count']} 条、正文 "
                       f"{pkg['clause_text_chars']} 字，哈希 {pkg['document_hash'][:10]}…（自足，无需旧文件）")

        payload_json = json.dumps(pkg, ensure_ascii=False)
        phash = P.payload_hash(pkg)
        conn.execute(
            "INSERT INTO packages(id,contract_id,direction,sender_side,recipient_side,format,round_no,"
            "spec_version,payload_json,payload_hash,baseline_hash,result_hash,status,summary,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, cid, "outbound", "A", "B", fmt, round_no, P.SPEC_VERSION, payload_json, phash,
             pkg.get("baseline", {}).get("content_hash") if fmt == "delta" else pkg["document_hash"],
             pkg.get("result_hash") if fmt == "delta" else pkg["document_hash"],
             "sent", summary, ts))
        snap = _insert_snapshot(
            conn, cid, side="A", author_id=actor["id"],
            kind="outbound_delta" if fmt == "delta" else "outbound_full", doc=doc, fmt=fmt,
            package_id=pid, parent_snapshot_id=baseline_snap["id"] if baseline_snap else c["base_snapshot_id"],
            round_no=round_no, note=note)
        conn.execute("UPDATE contracts SET base_snapshot_id=?, status='negotiating', "
                     "work_revision=work_revision+1, updated_at=? WHERE id=?", (snap["id"], ts, cid))
        if c["status"] == "ready_to_finalize":
            add_fact(conn, cid, "negotiation_reopened", account_id=actor["id"], side="A",
                     detail={"reason": "new_formal_version_after_acceptance", "package_id": pid}, created_at=ts)
        add_fact(conn, cid, "package_sent", account_id=actor["id"], side="A",
                 detail={"package_id": pid, "format": fmt, "round": round_no,
                         "clause_text_chars": pkg.get("clause_text_chars"),
                         "ops_text_chars": pkg.get("ops_text_chars"),
                         "payload_chars": P.package_payload_chars(pkg),
                         "hash": (pkg.get("result_hash") or pkg["document_hash"])[:12]}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"package": _package_brief_from_id(pid), "snapshot_id": snap["id"],
            "stats": {"payload_chars": P.package_payload_chars(pkg),
                      "clause_text_chars": pkg.get("clause_text_chars"),
                      "ops_text_chars": pkg.get("ops_text_chars"), "round_no": round_no}}


def _package_brief_from_id(pid: str) -> dict[str, Any]:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM packages WHERE id=?", (pid,)).fetchone()
        return _package_brief(conn, dict(row))
    finally:
        conn.close()


def withdraw_package(actor: dict[str, Any], cid: str, pid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER, ROLE_APPROVER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        p = conn.execute("SELECT * FROM packages WHERE id=? AND contract_id=?", (pid, cid)).fetchone()
        if p is None:
            raise ApiError(404, "PACKAGE_NOT_FOUND", pid)
        if p["direction"] != "outbound":
            raise ApiError(400, "BAD_DIRECTION", "只能撤回我方发出的正式提案")
        if p["status"] == "withdrawn":
            return {"package_id": pid, "status": "withdrawn"}
        rd = _readiness(conn, cid)
        if rd["ready"]:
            raise ApiError(409, "BOTH_ACCEPTED", "双方已就同一确定稿接受齐备并进入待定稿，不能撤回；如需修改请另开协商")
        ts = now_iso()
        conn.execute("UPDATE packages SET status='withdrawn', withdrawn_at=?, withdrawn_by=? WHERE id=?",
                     (ts, actor["id"], pid))
        add_fact(conn, cid, "proposal_withdrawn", account_id=actor["id"], side="A",
                 detail={"package_id": pid, "round": p["round_no"],
                         "note": "已发送事实与对方已回应均保留"}, created_at=ts)
        conn.commit()
        return {"package_id": pid, "status": "withdrawn", "withdrawn_at": ts}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 对方模拟端：收件核验 / 原子应用 / 清基线 / 补全请求 / 回稿 / 拒绝
# --------------------------------------------------------------------------- #
def get_package_for_actor(actor: dict[str, Any], pid: str) -> dict[str, Any]:
    conn = connect()
    try:
        p = conn.execute("SELECT * FROM packages WHERE id=?", (pid,)).fetchone()
        if p is None:
            raise ApiError(404, "PACKAGE_NOT_FOUND", pid)
        pkg = json.loads(p["payload_json"])
        # 实时回读核验（delta 尽量解析基线快照）
        baseline_doc = None
        if pkg.get("format") == "delta":
            base_hash = pkg["baseline"]["content_hash"]
            bs = conn.execute("SELECT * FROM snapshots WHERE contract_id=? AND content_hash=? "
                              "ORDER BY seq DESC LIMIT 1", (p["contract_id"], base_hash)).fetchone()
            if bs:
                baseline_doc = json.loads(bs["doc_json"])
            else:
                inbox = conn.execute("SELECT * FROM inbox_state WHERE contract_id=?",
                                     (p["contract_id"],)).fetchone()
                if inbox and inbox["current_snapshot_id"]:
                    _, baseline_doc = load_snapshot_doc(conn, inbox["current_snapshot_id"])
        verification = P.readback_package(pkg, baseline_doc)
        verification.pop("doc", None)
        return {"package": _package_brief(conn, dict(p)), "payload": pkg,
                "verification": verification}
    finally:
        conn.close()


def apply_package(actor: dict[str, Any], pid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_COUNTER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        p = conn.execute("SELECT * FROM packages WHERE id=?", (pid,)).fetchone()
        if p is None:
            raise ApiError(404, "PACKAGE_NOT_FOUND", pid)
        cid = p["contract_id"]
        c = get_contract_row(conn, cid)
        if c["status"] == "terminated":
            raise ApiError(409, "CONTRACT_TERMINATED", "合同已退出")
        if p["direction"] != "outbound":
            raise ApiError(400, "BAD_DIRECTION", "对方端只能应用发给对方的 outbound 包")
        if p["status"] == "withdrawn":
            raise ApiError(409, "PACKAGE_WITHDRAWN", "该正式提案已被我方撤回，不能应用或接受；历史事实保留")
        if p["status"] == "applied":
            snap = conn.execute("SELECT * FROM snapshots WHERE id=?", (p["applied_snapshot_id"],)).fetchone()
            conn.commit()
            return {"ok": True, "idempotent": True, "snapshot_id": snap["id"] if snap else None,
                    "status": "applied"}
        pkg = json.loads(p["payload_json"])
        inbox = conn.execute("SELECT * FROM inbox_state WHERE contract_id=?", (cid,)).fetchone()
        prev_doc = None
        baseline_doc = None
        if pkg["format"] == "delta":
            if inbox is None or inbox["cleared"] == 1 or not inbox["current_snapshot_id"]:
                raise ApiError(409, "BASELINE_MISSING",
                               "本地基线已被清除/缺失：变更包无法套用。请先请求我方补送 10000 字级完整整稿，"
                               "不能凭摘要自称已知全文。",
                               details={"code": "E_BASELINE_MISSING"})
            prev_snap, prev_doc = load_snapshot_doc(conn, inbox["current_snapshot_id"])
            baseline_doc = prev_doc
        else:
            if inbox and inbox["current_snapshot_id"]:
                _, prev_doc = load_snapshot_doc(conn, inbox["current_snapshot_id"])
        rb = P.readback_package(pkg, baseline_doc)
        if not rb["ok"]:
            ts = now_iso()
            conn.execute("UPDATE packages SET status='apply_failed', apply_problems_json=? WHERE id=?",
                         (json.dumps(rb["problems"], ensure_ascii=False), pid))
            add_fact(conn, cid, "package_apply_failed", account_id=actor["id"], side="B",
                     detail={"package_id": pid, "problems": [x.get("code") for x in rb["problems"]]},
                     created_at=ts)
            conn.commit()
            raise ApiError(422, "ATOMIC_APPLY_FAILED",
                           "回包存在多个操作时未全部合法：已保留原基线稿，未应用任何半份操作",
                           details={"problems": rb["problems"]})
        new_doc = rb["doc"]
        ts = now_iso()
        snap = _insert_snapshot(
            conn, cid, side="B", author_id=actor["id"],
            kind="received_delta" if pkg["format"] == "delta" else "received_full",
            doc=new_doc, fmt=pkg["format"], package_id=pid,
            parent_snapshot_id=(inbox["current_snapshot_id"] if inbox and pkg["format"] == "delta" else None),
            round_no=p["round_no"], note="对方收件端核验应用")
        conn.execute(
            "INSERT INTO inbox_state(contract_id,recipient_side,current_snapshot_id,baseline_hash,cleared,updated_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(contract_id) DO UPDATE SET "
            "current_snapshot_id=excluded.current_snapshot_id, baseline_hash=excluded.baseline_hash, "
            "cleared=0, updated_at=excluded.updated_at",
            (cid, "B", snap["id"], rb["reconstructed_hash"], 0, ts))
        conn.execute("UPDATE packages SET status='applied', applied_snapshot_id=?, applied_at=?, "
                     "apply_problems_json=NULL WHERE id=?", (snap["id"], ts, pid))
        diff = P.diff_docs(prev_doc, new_doc) if prev_doc else None
        add_fact(conn, cid, "package_applied", account_id=actor["id"], side="B",
                 detail={"package_id": pid, "format": pkg["format"], "snapshot_id": snap["id"],
                         "hash": rb["reconstructed_hash"][:12],
                         "added": (diff or {}).get("summary", {}).get("added"),
                         "modified": (diff or {}).get("summary", {}).get("modified"),
                         "deleted": (diff or {}).get("summary", {}).get("deleted")}, created_at=ts)
        conn.commit()
        return {"ok": True, "snapshot_id": snap["id"], "hash": rb["reconstructed_hash"],
                "verification": {"hash_match": True, "problems": []}, "diff": diff}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def clear_counter_baseline(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_COUNTER)
    conn = connect()
    try:
        ts = now_iso()
        conn.execute(
            "INSERT INTO inbox_state(contract_id,recipient_side,current_snapshot_id,baseline_hash,cleared,updated_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(contract_id) DO UPDATE SET current_snapshot_id=NULL, "
            "baseline_hash=NULL, cleared=1, updated_at=excluded.updated_at",
            (cid, "B", None, None, 1, ts))
        add_fact(conn, cid, "baseline_cleared", account_id=actor["id"], side="B",
                 detail={"action": "simulate_counterparty_clears_local_baseline"}, created_at=ts)
        conn.commit()
        return {"cleared": True}
    finally:
        conn.close()


def request_supplement(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_COUNTER)
    conn = connect()
    try:
        add_fact(conn, cid, "baseline_supplement_request", account_id=actor["id"], side="B",
                 detail={"request": "基线缺失，请补送自足完整整稿（不得仅凭摘要）"})
        conn.commit()
        return {"requested": True}
    finally:
        conn.close()


def create_counter_reply(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_COUNTER)
    fmt = body.get("format", "delta")
    if fmt not in ("full", "delta"):
        raise ApiError(422, "BAD_FORMAT", "回稿格式必须是 full 或 delta")
    ops = body.get("ops") or []
    if not isinstance(ops, list) or not ops:
        raise ApiError(422, "VALIDATION", "回稿必须包含至少一个稳定条款/变量操作 ops")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        if c["status"] in ("terminated", "finalized"):
            raise ApiError(409, "CONTRACT_NOT_NEGOTIABLE", f"合同状态 {c['status']} 不能回稿")
        inbox = conn.execute("SELECT * FROM inbox_state WHERE contract_id=?", (cid,)).fetchone()
        if inbox is None or not inbox["current_snapshot_id"]:
            raise ApiError(409, "BASELINE_MISSING",
                           "对方端还没有可作为回稿基线的已应用完整稿，请先收稿并核验应用整稿/变更包")
        base_snap, base_doc = load_snapshot_doc(conn, inbox["current_snapshot_id"])
        pseudo = {"format": "delta", "baseline": {"content_hash": P.doc_hash(base_doc)}, "ops": ops}
        applied = P.apply_delta(pseudo, base_doc)
        if not applied["ok"]:
            ts = now_iso()
            add_fact(conn, cid, "counter_reply_rejected_atomic", account_id=actor["id"], side="B",
                     detail={"problems": [x.get("code") for x in applied["problems"]]}, created_at=ts)
            conn.commit()
            raise ApiError(422, "ATOMIC_APPLY_FAILED",
                           "对方回包的多个操作未全部合法：原稿保留，未形成任何半份组合",
                           details={"problems": applied["problems"]})
        candidate = applied["doc"]
        round_no = int(conn.execute(
            "SELECT COALESCE(MAX(round_no),0)+1 r FROM packages WHERE contract_id=?", (cid,)).fetchone()["r"])
        pid = new_id("pkg")
        ts = now_iso()
        note = body.get("note", "") or ""
        if fmt == "delta":
            pkg = P.build_delta_package(
                package_id=pid, contract_id=cid, round_no=round_no, sender_side="B",
                base_doc=base_doc, new_doc=candidate, created_at=ts, ops=ops, note=note)
            summary = (f"对方变更回稿 R{round_no}：{pkg['op_count']} 个操作，携带改文 "
                       f"{pkg['ops_text_chars']} 字；基线 {pkg['baseline']['content_hash'][:10]}…")
        else:
            pkg = P.build_full_package(
                package_id=pid, contract_id=cid, round_no=round_no, sender_side="B",
                doc=candidate, created_at=ts, note=note)
            summary = (f"对方整稿回稿 R{round_no}：{pkg['clause_count']} 条、正文 "
                       f"{pkg['clause_text_chars']} 字（自足完整稿）")
        conn.execute(
            "INSERT INTO packages(id,contract_id,direction,sender_side,recipient_side,format,round_no,"
            "spec_version,payload_json,payload_hash,baseline_hash,result_hash,status,summary,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, cid, "inbound", "B", "A", fmt, round_no, P.SPEC_VERSION,
             json.dumps(pkg, ensure_ascii=False), P.payload_hash(pkg),
             pkg.get("baseline", {}).get("content_hash") if fmt == "delta" else pkg["document_hash"],
             pkg.get("result_hash") if fmt == "delta" else pkg["document_hash"],
             "sent", summary, ts))
        snap = _insert_snapshot(
            conn, cid, side="B", author_id=actor["id"],
            kind="inbound_reply_delta" if fmt == "delta" else "inbound_reply_full",
            doc=candidate, fmt=fmt, package_id=pid, parent_snapshot_id=base_snap["id"],
            round_no=round_no, note=note)
        conn.execute("UPDATE inbox_state SET current_snapshot_id=?, baseline_hash=?, cleared=0, updated_at=? "
                     "WHERE contract_id=?", (snap["id"], P.doc_hash(candidate), ts, cid))
        reopened = c["status"] == "ready_to_finalize"
        conn.execute("UPDATE contracts SET status='negotiating', updated_at=? WHERE id=?", (ts, cid))
        add_fact(conn, cid, "counter_reply_sent", account_id=actor["id"], side="B",
                 detail={"package_id": pid, "format": fmt, "round": round_no,
                         "snapshot_id": snap["id"], "hash": P.doc_hash(candidate)[:12],
                         "op_count": len(ops), "external_acceptance_pending": True}, created_at=ts)
        # 对方回稿与内部未完建议同时到达：内部建议不自动并入外发稿，只在校验当前外发候选时提示；
        # 任何内部妥协都不等于对方同意（对外确认仍走主任务批准 + 对方完整接受）。
        sync_topics_after_external_reply(conn, cid, pid, ts)

        if reopened:
            add_fact(conn, cid, "negotiation_reopened", account_id=actor["id"], side="B",
                     detail={"reason": "counterparty_changed_after_both_acceptance", "package_id": pid},
                     created_at=ts)
        conn.commit()
        diff = P.diff_docs(base_doc, candidate)
        return {"package_id": pid, "snapshot_id": snap["id"], "round_no": round_no,
                "diff": diff, "summary": summary}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_full_reply_document(actor: dict[str, Any], cid: str, doc: dict[str, Any],
                               note: str = "", ancestor_snapshot_id: str | None = None) -> dict[str, Any]:
    """对方基于其持有的某份旧整稿，直接回传一份自足 full 回稿（用于“插条后旧位置回稿”）。

    与 create_counter_reply 的区别：回稿文档由调用方按旧文件整体给出（可能早于我方插条轮次），
    服务端仍做完整性校验、落包、冻结 B 侧快照；合并阶段按稳定 id + 共同祖先处理。
    """
    require_roles(actor, ROLE_COUNTER)
    problems = P.validate_doc(doc)
    if P.has_blocking_problem(problems):
        raise ApiError(422, "INTEGRITY_BLOCKED", "对方整稿回稿存在悬空引用等完整性问题",
                       details={"problems": problems})
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        if c["status"] in ("terminated", "finalized"):
            raise ApiError(409, "CONTRACT_NOT_NEGOTIABLE", f"合同状态 {c['status']} 不能回稿")
        round_no = int(conn.execute(
            "SELECT COALESCE(MAX(round_no),0)+1 r FROM packages WHERE contract_id=?", (cid,)).fetchone()["r"])
        pid = new_id("pkg")
        ts = now_iso()
        pkg = P.build_full_package(package_id=pid, contract_id=cid, round_no=round_no,
                                   sender_side="B", doc=doc, created_at=ts, note=note)
        conn.execute(
            "INSERT INTO packages(id,contract_id,direction,sender_side,recipient_side,format,round_no,"
            "spec_version,payload_json,payload_hash,baseline_hash,result_hash,status,summary,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, cid, "inbound", "B", "A", "full", round_no, P.SPEC_VERSION,
             json.dumps(pkg, ensure_ascii=False), P.payload_hash(pkg), pkg["document_hash"],
             pkg["document_hash"], "sent",
             f"对方旧稿整稿回件 R{round_no}：{pkg['clause_count']} 条、正文 {pkg['clause_text_chars']} 字（自足）", ts))
        snap = _insert_snapshot(conn, cid, side="B", author_id=actor["id"],
                                kind="inbound_reply_full_oldbase", doc=doc, fmt="full",
                                package_id=pid, parent_snapshot_id=ancestor_snapshot_id,
                                round_no=round_no, note=note or "基于插条前旧整稿的回件")
        conn.execute(
            "INSERT INTO inbox_state(contract_id,recipient_side,current_snapshot_id,baseline_hash,cleared,updated_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(contract_id) DO UPDATE SET "
            "current_snapshot_id=excluded.current_snapshot_id, baseline_hash=excluded.baseline_hash, "
            "cleared=0, updated_at=excluded.updated_at",
            (cid, "B", snap["id"], P.doc_hash(doc), 0, ts))
        conn.execute("UPDATE contracts SET status='negotiating', updated_at=? WHERE id=?", (ts, cid))
        add_fact(conn, cid, "counter_reply_sent", account_id=actor["id"], side="B",
                 detail={"package_id": pid, "format": "full_oldbase", "round": round_no,
                         "snapshot_id": snap["id"], "hash": P.doc_hash(doc)[:12]}, created_at=ts)
        conn.commit()
        return {"package_id": pid, "snapshot_id": snap["id"], "round_no": round_no}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def compare_versions(actor: dict[str, Any], cid: str, left_snapshot_id: str,
                      right_snapshot_id: str) -> dict[str, Any]:
    """任意两个确定稿快照的条款级差异 + 受影响引用分析（回稿对照页使用）。"""
    conn = connect()
    try:
        ls, ld = load_snapshot_doc(conn, left_snapshot_id)
        rs, rd = load_snapshot_doc(conn, right_snapshot_id)
        if ls["contract_id"] != cid or rs["contract_id"] != cid:
            raise ApiError(400, "SNAPSHOT_CONTRACT_MISMATCH", "对照快照不属于该合同")
        report = P.diff_docs(ld, rd)
        report["left"] = {"snapshot_id": ls["id"], "seq": ls["seq"], "side": ls["side"],
                          "kind": ls["kind"], "hash": ls["content_hash"],
                          "created_at": ls["created_at"], "package_id": ls["package_id"],
                          "rendered": P.render_doc(ld)}
        report["right"] = {"snapshot_id": rs["id"], "seq": rs["seq"], "side": rs["side"],
                            "kind": rs["kind"], "hash": rs["content_hash"],
                            "created_at": rs["created_at"], "package_id": rs["package_id"],
                            "rendered": P.render_doc(rd)}
        return report
    finally:
        conn.close()


def reject_package(actor: dict[str, Any], pid: str, body: dict[str, Any]) -> dict[str, Any]:
    conn = connect()
    try:
        p = conn.execute("SELECT * FROM packages WHERE id=?", (pid,)).fetchone()
        if p is None:
            raise ApiError(404, "PACKAGE_NOT_FOUND", pid)
        p = dict(p)
        is_counter_action = actor["role"] == ROLE_COUNTER and p["direction"] == "outbound"
        is_internal_action = actor["role"] in INTERNAL_ROLES and p["direction"] == "inbound"
        if not (is_counter_action or is_internal_action):
            raise ApiError(403, "FORBIDDEN", "你不能拒绝该方向的文书包")
        reason = (body.get("reason") or "").strip() or "（未填写理由）"
        ts = now_iso()
        conn.execute("UPDATE packages SET status='rejected' WHERE id=?", (pid,))
        rid = new_id("rej")
        conn.execute(
            "INSERT INTO rejections(id,contract_id,side,account_id,snapshot_id,package_id,reason,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (rid, p["contract_id"], actor["side"] if "side" in actor else SIDE_BY_ROLE[actor["role"]],
             actor["id"], p.get("applied_snapshot_id"), pid, reason, ts))
        conn.execute("UPDATE contracts SET status='negotiating', updated_at=? WHERE id=?",
                     (ts, p["contract_id"]))
        add_fact(conn, p["contract_id"], "package_rejected", account_id=actor["id"],
                 side=SIDE_BY_ROLE[actor["role"]],
                 detail={"package_id": pid, "reason": reason[:200]}, created_at=ts)
        conn.commit()
        return {"package_id": pid, "status": "rejected", "rejection_id": rid}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 我方采纳对方回稿（整份替换 或 稳定身份三方合并）
# --------------------------------------------------------------------------- #
def adopt_reply(actor: dict[str, Any], pid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    mode = body.get("mode", "replace")
    if mode not in ("replace", "merge_stable"):
        raise ApiError(422, "BAD_MODE", "adopt mode 必须是 replace 或 merge_stable")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        p = conn.execute("SELECT * FROM packages WHERE id=?", (pid,)).fetchone()
        if p is None or p["direction"] != "inbound":
            raise ApiError(404, "PACKAGE_NOT_FOUND", "未找到对应的对方回稿包")
        cid = p["contract_id"]
        c = get_contract_row(conn, cid)
        if c["status"] in ("terminated", "finalized"):
            raise ApiError(409, "CONTRACT_NOT_EDITABLE", f"合同状态 {c['status']}")
        reply_snap = conn.execute("SELECT * FROM snapshots WHERE package_id=? ORDER BY seq DESC LIMIT 1",
                                  (pid,)).fetchone()
        if reply_snap is None:
            raise ApiError(409, "REPLY_SNAPSHOT_MISSING", "回稿没有可还原的完整确定稿")
        incoming = json.loads(reply_snap["doc_json"])
        current = load_working_doc(conn, cid)
        merge_info = None
        if mode == "merge_stable":
            if not reply_snap["parent_snapshot_id"]:
                raise ApiError(409, "ANCESTOR_MISSING",
                               "该回稿缺少共同基线快照，无法三方合并；请改用整份替换或要求对方基于最新稿回稿")
            _, ancestor = load_snapshot_doc(conn, reply_snap["parent_snapshot_id"])
            merged = P.merge_by_stable_id(ancestor, current, incoming)
            if merged["conflicts"]:
                raise ApiError(422, "MERGE_CONFLICT",
                               "稳定条款合并存在双方同改冲突，不能自动采纳，请在对照页人工裁决",
                               details={"conflicts": merged["conflicts"]})
            target_doc = merged["doc"]
            merge_info = {k: merged[k] for k in ("applied_incoming", "kept_current", "conflicts")}
        else:
            target_doc = incoming
        # 重写工作稿
        conn.execute("DELETE FROM clauses WHERE contract_id=?", (cid,))
        conn.execute("DELETE FROM variables WHERE contract_id=?", (cid,))
        _persist_doc_as_working(conn, cid, target_doc)
        ts = now_iso()
        conn.execute("UPDATE contracts SET base_snapshot_id=?, work_revision=work_revision+1, "
                     "status='negotiating', updated_at=? WHERE id=?", (reply_snap["id"], ts, cid))
        add_fact(conn, cid, "reply_adopted", account_id=actor["id"], side="A",
                 detail={"package_id": pid, "mode": mode, "snapshot_id": reply_snap["id"],
                         "merge": merge_info or {}}, created_at=ts)
        conn.commit()
        return {"adopted": True, "mode": mode, "contract_id": cid,
                "base_snapshot_id": reply_snap["id"], "merge": merge_info}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 接受（绑定完整可读快照）/ 双方齐备 -> 待定稿 / 定稿 / 退出
# --------------------------------------------------------------------------- #
def _resolve_accept_snapshot(conn, actor: dict[str, Any], cid: str, snapshot_id: str | None) -> dict[str, Any]:
    side = SIDE_BY_ROLE[actor["role"]]
    if snapshot_id:
        snap, doc = load_snapshot_doc(conn, snapshot_id)
        if snap["contract_id"] != cid:
            raise ApiError(400, "SNAPSHOT_CONTRACT_MISMATCH", "快照不属于该合同")
        if snap["side"] != side:
            raise ApiError(403, "SNAPSHOT_SIDE_MISMATCH",
                           f"{side} 方只能接受本方持有的完整确定稿快照（接受必须绑定可完整读取的合同）")
        return snap
    if side == "B":
        inbox = conn.execute("SELECT * FROM inbox_state WHERE contract_id=?", (cid,)).fetchone()
        if inbox is None or not inbox["current_snapshot_id"]:
            raise ApiError(409, "NO_READABLE_DRAFT", "对方端尚无已应用的完整稿，不能接受")
        snap, _ = load_snapshot_doc(conn, inbox["current_snapshot_id"])
        return snap
    row = conn.execute("SELECT * FROM snapshots WHERE contract_id=? AND side='A' ORDER BY seq DESC LIMIT 1",
                       (cid,)).fetchone()
    if row is None:
        raise ApiError(409, "NO_READABLE_DRAFT", "我方尚无正式发出的完整稿，不能接受")
    return dict(row)


def accept_draft(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    if actor["role"] == ROLE_COUNTER:
        pass
    elif actor["role"] in (ROLE_OFFICER, ROLE_APPROVER):
        pass
    else:
        raise ApiError(403, "FORBIDDEN_ROLE",
                       "法务/财务只对岗位负责的议题文字在议题内确认，不代表任何一方作出全约接受；"
                       "全约接受由经办或业务负责人作出")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        if c["status"] == "terminated":
            raise ApiError(409, "CONTRACT_TERMINATED", "合同已退出，不能接受")
        if c["status"] == "finalized":
            final = conn.execute("SELECT * FROM final_contracts WHERE contract_id=?", (cid,)).fetchone()
            if final:
                conn.commit()
                return {"already_finalized": True, "final": dict(final)}
        snap = _resolve_accept_snapshot(conn, actor, cid, body.get("snapshot_id"))
        doc = json.loads(snap["doc_json"])
        if P.doc_hash(doc) != snap["content_hash"]:
            raise ApiError(409, "SNAPSHOT_TAMPERED", "接受的确定稿哈希核验失败")
        problems = P.validate_doc(doc)
        if P.has_blocking_problem(problems):
            raise ApiError(422, "DRAFT_NOT_ACCEPTABLE", "拟接受的稿件完整性校验未通过",
                           details={"problems": problems})
        side = SIDE_BY_ROLE[actor["role"]]
        existing = conn.execute(
            "SELECT * FROM acceptances WHERE contract_id=? AND side=? AND content_hash=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (cid, side, snap["content_hash"])).fetchone()
        if existing:
            conn.commit()
            return {"acceptance": dict(existing), "idempotent": True,
                    "readiness": _readiness(conn, cid)}
        aid = new_id("acc")
        ts = now_iso()
        conn.execute(
            "INSERT INTO acceptances(id,contract_id,side,account_id,snapshot_id,package_id,content_hash,"
            "round_no,comment,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (aid, cid, side, actor["id"], snap["id"], snap["package_id"], snap["content_hash"],
             snap["round_no"], body.get("comment", ""), ts))
        # 旧哈希的接受标记为被取代，但事实行保留
        conn.execute("UPDATE acceptances SET superseded=1 WHERE contract_id=? AND content_hash!=?",
                     (cid, snap["content_hash"]))
        add_fact(conn, cid, "acceptance_recorded", account_id=actor["id"], side=side,
                 detail={"acceptance_id": aid, "snapshot_id": snap["id"],
                         "content_hash": snap["content_hash"][:12], "round": snap["round_no"],
                         "binding": "full_readable_snapshot", "comment": body.get("comment", "")[:100]},
                 created_at=ts)
        rd = _readiness(conn, cid)
        if rd["ready"] and c["status"] != "ready_to_finalize":
            conn.execute("UPDATE contracts SET status='ready_to_finalize', updated_at=? WHERE id=?", (ts, cid))
            add_fact(conn, cid, "both_accepted", account_id=actor["id"], side=side,
                     detail={"hash": rd["hash"][:12], "a_acceptance": rd["a"]["id"],
                             "b_acceptance": rd["b"]["id"],
                             "note": "双方接受均绑定同一哈希的完整可读稿，进入待定稿"}, created_at=ts)
        elif not rd["ready"] and c["status"] == "ready_to_finalize":
            conn.execute("UPDATE contracts SET status='negotiating', updated_at=? WHERE id=?", (ts, cid))
        conn.commit()
        return {"acceptance": {"id": aid, "side": side, "snapshot_id": snap["id"],
                               "content_hash": snap["content_hash"], "created_at": ts},
                "readiness": rd}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def finalize_contract(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER, ROLE_APPROVER)
    sync = sync_topics_to_outbound(actor, cid)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        existing = conn.execute("SELECT * FROM final_contracts WHERE contract_id=?", (cid,)).fetchone()
        if existing:
            conn.commit()
            return {"final": dict(existing), "idempotent": True}
        rd = _readiness(conn, cid)
        if not rd["ready"]:
            raise ApiError(409, "NOT_READY", "双方尚未就同一完整稿齐备接受，不能定稿", details=rd)
        snap = conn.execute("SELECT * FROM snapshots WHERE id=?", (rd["latest_snapshot_id"],)).fetchone()
        ts = now_iso()
        fid = new_id("final")
        conn.execute(
            "INSERT INTO final_contracts(id,contract_id,content_hash,doc_json,a_acceptance_id,"
            "b_acceptance_id,finalized_by,finalized_at) VALUES (?,?,?,?,?,?,?,?)",
            (fid, cid, rd["hash"], snap["doc_json"], rd["a"]["id"], rd["b"]["id"], actor["id"], ts))
        conn.execute("UPDATE contracts SET status='finalized', updated_at=? WHERE id=?", (ts, cid))
        add_fact(conn, cid, "contract_finalized", account_id=actor["id"], side="A",
                 detail={"final_id": fid, "hash": rd["hash"][:12],
                         "a_acceptance": rd["a"]["id"], "b_acceptance": rd["b"]["id"],
                         "note": "本地确认定稿，未调用任何电子签服务"}, created_at=ts)
        conn.commit()
        row = conn.execute("SELECT * FROM final_contracts WHERE id=?", (fid,)).fetchone()
        return {"final": dict(row)}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def exit_contract(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        if c["status"] == "terminated":
            conn.commit()
            return {"contract_id": cid, "status": "terminated"}
        reason = (body.get("reason") or "一方退出本次协商").strip()
        ts = now_iso()
        conn.execute("UPDATE contracts SET status='terminated', exited_by=?, exit_reason=?, exited_at=?, "
                     "updated_at=? WHERE id=?", (actor["id"], reason, ts, ts, cid))
        add_fact(conn, cid, "contract_exited", account_id=actor["id"], side=SIDE_BY_ROLE[actor["role"]],
                 detail={"reason": reason}, created_at=ts)
        conn.commit()
        return {"contract_id": cid, "status": "terminated", "reason": reason, "exited_at": ts}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_acceptances(actor: dict[str, Any], cid: str) -> list[dict[str, Any]]:
    """全部接受记录（含被后续改稿取代的历史接受），每条都可凭 snapshot_id 还原完整稿。"""
    conn = connect()
    try:
        get_contract_row(conn, cid)
        names = account_name_map(conn)
        out = []
        for r in conn.execute(
                "SELECT * FROM acceptances WHERE contract_id=? ORDER BY created_at, rowid", (cid,)).fetchall():
            d = dict(r)
            d["account_name"] = names.get(d["account_id"], d["account_id"])
            out.append(d)
        return out
    finally:
        conn.close()


def download_package(actor: dict[str, Any], pid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """下载/查看原始包：记录事实，但绝不产生接受。"""
    conn = connect()
    try:
        p = conn.execute("SELECT * FROM packages WHERE id=?", (pid,)).fetchone()
        if p is None:
            raise ApiError(404, "PACKAGE_NOT_FOUND", pid)
        pkg = json.loads(p["payload_json"])
        add_fact(conn, p["contract_id"], "package_downloaded", account_id=actor["id"],
                 side=SIDE_BY_ROLE[actor["role"]], detail={"package_id": pid, "format": pkg.get("format")})
        conn.commit()
        return dict(p), pkg
    finally:
        conn.close()


# =========================================================================== #
# 跨岗位议题办理：独立建议 / 经办组稿 / 相关岗确认 / 落稿重核 / 外发候选
#
# 口径（题目第 3 段）：
# - 默认实现「独立建议」协作：岗位并行写各自建议，经办明确选用或调和成完整候选；
#   不把多个岗位的独立通过自动相加成「最终批准」。
# - 每张建议把「可共享主张与理由」与「岗位私密底线/取舍顺序」严格分表存储；
#   私密字段只在 proposer/owner/approver 读取本岗位建议时返回，外部、其他岗位、
#   组稿/导出/外发候选/错误信息一律不含。
# - 经办组稿必须检查不同建议前提是否共存；冲突显式列出而不是被覆盖。
# - 最终确认绑定「被采用的文字 + 必要前提 + 条款锚点」的候选哈希，
#   而不是各岗位在自己建议卡上打勾。
# ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="= ="
TOPIC_OPEN = {"open", "needs_rerun", "assembling", "pending_confirm"}
TOPIC_BUSY = {"needs_rerun", "assembling", "pending_confirm"}


def _audit(actor: dict[str, Any], action: str, result: str, detail: dict[str, Any] | None = None,
           at: str | None = None) -> None:
    """敏感动作审计（离岗回收/作用域确认尝试/外部底线探查）；独立事务，不影响主事务。"""
    c2 = connect()
    try:
        c2.execute("INSERT INTO audit_log(id,account_id,action,result,detail_json,at) VALUES (?,?,?,?,?,?)",
                   (new_id("audit"), actor["id"], action, result,
                    json.dumps(detail or {}, ensure_ascii=False), at or now_iso()))
        c2.commit()
    finally:
        c2.close()


def _require_topic_team(actor: dict[str, Any]) -> None:
    if actor["role"] not in (ROLE_LEGAL, ROLE_FINANCE, ROLE_APPROVER, ROLE_OFFICER):
        raise ApiError(403, "FORBIDDEN_ROLE", "只有内部岗位（经办/法务/财务/业务负责人）可参与议题办理")


TOPIC_OPEN_STATUS = {"open", "needs_rerun", "assembling", "pending_confirm"}
TOPIC_BUSY_STATUS = {"needs_rerun", "assembling", "pending_confirm"}
TOPIC_MODE = "independent"   # 只实现独立建议模式；共同稿模式明确不做


def _audit(actor: dict[str, Any], action: str, result: str, detail: dict[str, Any] | None = None,
           at: str | None = None) -> None:
    """敏感动作审计（离岗回收/作用域确认尝试/外部底线探查）；独立事务，不影响主事务。"""
    c2 = connect()
    try:
        c2.execute("INSERT INTO audit_log(id,account_id,action,result,detail_json,at) VALUES (?,?,?,?,?,?)",
                   (new_id("audit"), actor["id"], action, result,
                    json.dumps(detail or {}, ensure_ascii=False), at or now_iso()))
        c2.commit()
    finally:
        c2.close()


def _require_topic_team(actor: dict[str, Any]) -> None:
    if actor["role"] not in (ROLE_LEGAL, ROLE_FINANCE, ROLE_APPROVER, ROLE_OFFICER):
        raise ApiError(403, "FORBIDDEN_ROLE", "只有内部岗位（经办/法务/财务/业务负责人）可参与议题办理")


# --------------------------------------------------------------------------- #
# 读取与角色塑形
# --------------------------------------------------------------------------- #
def _required_roles(comp: dict[str, Any], active: list[dict[str, Any]]) -> list[str]:
    """最终候选的相关岗：本议题提交过建议的所有岗位都必须确认同一份最终文字。

    这样任何岗位都不会看不到自己必须负责的最终承诺；与议题完全无关的岗位（没有提交建议）
    不在相关岗范围，也不能代替相关岗扩大确认范围。
    """
    roles = list(dict.fromkeys(p["role"] for p in active))
    order = list(T.RESPONSIBLE_ROLES) + ["officer"]
    return sorted(roles, key=lambda r: order.index(r) if r in order else 99)


def _load_topic(conn, tid: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM topics WHERE id=?", (tid,)).fetchone()
    if row is None:
        raise ApiError(404, "TOPIC_NOT_FOUND", f"议题不存在：{tid}")
    return dict(row)


def _proposals(conn, tid: str) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM topic_proposals WHERE topic_id=? ORDER BY created_at, rowid", (tid,)).fetchall()]


def _active_proposals(conn, tid: str) -> list[dict[str, Any]]:
    return [p for p in _proposals(conn, tid) if p["status"] == "submitted"]


def _confirmations(conn, tid: str) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM topic_confirmations WHERE topic_id=? AND revoked_at IS NULL "
        "ORDER BY created_at, rowid", (tid,)).fetchall()]


def _clock_total(conn, tid: str, role: str) -> int:
    row = conn.execute("SELECT COALESCE(SUM(minutes),0) m FROM topic_clock_events WHERE topic_id=? AND role=?",
                       (tid, role)).fetchone()
    return int(row["m"])


def _clock(conn, tid: str) -> tuple[dict[int, int], list[dict[str, Any]]]:
    by_role: dict[str, int] = {}
    events = []
    for r in conn.execute("SELECT * FROM topic_clock_events WHERE topic_id=? ORDER BY created_at, rowid",
                          (tid,)).fetchall():
        d = dict(r)
        by_role[d["role"]] = by_role.get(d["role"], 0) + int(d["minutes"])
        events.append(d)
    return by_role, events


def _scope_json(topic: dict[str, Any]) -> dict[str, Any]:
    try:
        return json.loads(topic.get("scope_json") or "{}")
    except json.JSONDecodeError:
        return {}


def _composition_json(topic: dict[str, Any]) -> dict[str, Any]:
    try:
        return json.loads(topic.get("composition_json") or "{}")
    except json.JSONDecodeError:
        return {}


def _decisions_json(topic: dict[str, Any]) -> dict[str, Any]:
    try:
        v = json.loads(topic.get("decisions_json") or "{}")
        return v if isinstance(v, dict) else {}
    except json.JSONDecodeError:
        return {}


def _recheck_list(topic: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        v = json.loads(topic.get("recheck_json") or "[]")
        return v if isinstance(v, list) else []
    except json.JSONDecodeError:
        return []


def _names(conn) -> dict[str, str]:
    return {r["id"]: r["display_name"] for r in conn.execute("SELECT id,display_name FROM accounts").fetchall()}


def _role_status(topic: dict[str, Any], active: list[dict[str, Any]],
                 confs: list[dict[str, Any]], clock_by_role: dict[str, int],
                 expected_roles: list[str] | None = None) -> list[dict[str, Any]]:
    out = []
    for role in T.RESPONSIBLE_ROLES:
        mine = [p for p in active if p["role"] == role]
        waits = None
        if role == "legal":
            waits = "合同修订无需先行"
        elif role == "finance":
            waits = ("待法务确认当前文字" if not any(c["role"] == "legal" for c in confs) else "法务已确认，可基于最新文字")
        elif role == "approver":
            waits = ("待法务、财务确认" if not any(c["role"] in ("legal", "finance") for c in confs) else "已有岗位确认，等待全部齐备")
        done = len(mine)
        out.append({
            "role": role, "role_name": T.ROLE_NAMES[role],
            "submitted": done, "proposal_roles": [p["id"] for p in mine],
            "is_required": (expected_roles is not None and role in expected_roles)
                           or (expected_roles is None and done > 0),
            "confirmed": any(c["role"] == role for c in confs),
            "clock_minutes": clock_by_role.get(role, 0),
            "waiting": waits,
        })
    return out


def topic_detail(actor: dict[str, Any], tid: str) -> dict[str, Any]:
    _require_topic_team(actor)
    conn = connect()
    try:
        topic = _load_topic(conn, tid)
        names = _names(conn)
        active = _active_proposals(conn, tid)
        confs = _confirmations(conn, tid)
        clock_by_role, clock_events = _clock(conn, tid)
        doc = load_working_doc(conn, topic["contract_id"])
        shared_cards = [json.loads(p["card_json"]) for p in active]
        analysis = T.analyze(shared_cards, doc)
        visible = []
        for p in _proposals(conn, tid):
            card = json.loads(p["card_json"])
            item = {
                "id": p["id"], "role": p["role"], "role_name": T.ROLE_NAMES.get(p["role"], p["role"]),
                "author_id": p["author_id"], "author_name": names.get(p["author_id"], p["author_id"]),
                "status": p["status"], "created_at": p["created_at"],
                "withdrawn_at": p["withdrawn_at"], "card": card,
                "private_visible": False, "decided": None,
            }
            # 私密理由/底线只限本岗位可见（其它岗位、经办与外部一律只能看共享理由）
            if actor["role"] == p["role"]:
                item["private_visible"] = True
                item["private"] = json.loads(p["private_json"] or "{}")
            visible.append(item)
        comp = _composition_json(topic)
        decisions = _decisions_json(topic)
        for item in visible:
            if item["status"] in ("not_chosen", "withdrawn"):
                item["decided"] = decisions.get("proposal_reasons", {}).get(item["id"])
        adopted = next((p["id"] for p in visible if p["status"] == "adopted"), None)
        conflicts = _decision_conflicts(visible, confs, topic, decisions)
        expected_roles = _required_roles(comp, active)
        return {
            "view": "topic",
            "topic": _topic_public(topic),
            "contract_id": topic["contract_id"],
            "proposals": visible,
            "analysis": analysis,
            "confirmations": _confirmations_public(confs, names),
            "candidate": _candidate_public(topic),
            "composition": comp,
            "decision": {"adopted_id": adopted, "conflicts": conflicts},
            "role_status": _role_status(topic, active, confs, clock_by_role, expected_roles),
            "clock": {"by_role": clock_by_role, "events": clock_events},
            "rerun": {"pending": topic["pending_rerun"], "reason": topic["rerun_reason"]},
            "my_role": actor["role"],
            "my_can_act": actor["role"] in T.RESPONSIBLE_ROLES,
            "my_required": actor["role"] in expected_roles,
            "can_assemble": actor["role"] == ROLE_OFFICER,
            "recheck_list": _recheck_list(topic),
        }
    finally:
        conn.close()


def _topic_public(topic: dict[str, Any]) -> dict[str, Any]:
    keep = ("id", "contract_id", "title", "mode", "status", "created_at", "updated_at",
            "closed_at", "closed_by", "pending_rerun", "rerun_reason", "run_note",
            "run_suspends_clock", "adopt_suggestion_id", "deployed_at", "deployed_by",
            "deployed_clause_id", "candidate_created_at", "open_breach")
    return {k: topic.get(k) for k in keep}


def _confirmations_public(confs: list[dict[str, Any]], names: dict[str, str]) -> list[dict[str, Any]]:
    out = []
    for c in confs:
        try:
            scope = json.loads(c["scope_json"])
        except json.JSONDecodeError:
            scope = {}
        out.append({"id": c["id"], "role": c["role"], "role_name": T.ROLE_NAMES.get(c["role"], c["role"]),
                    "account_id": c["account_id"], "account_name": names.get(c["account_id"], c["account_id"]),
                    "candidate_hash": c["candidate_hash"], "scope": scope, "decision": c["decision"],
                    "comment": c["comment"], "created_at": c["created_at"]})
    return out


def _candidate_public(topic: dict[str, Any]) -> dict[str, Any] | None:
    if not topic.get("candidate_hash"):
        return None
    comp = _composition_json(topic)
    return {
        "text": topic.get("candidate_text") or "",
        "hash": topic.get("candidate_hash"),
        "created_at": topic.get("candidate_created_at"),
        "origin": comp.get("origin"),
        "scope": comp.get("scope") or {},
        "included": [i.get("proposal_index") for i in comp.get("includes") or [] if i.get("proposal_index") is not None],
        "premises": comp.get("premises") or [],
        "origin_note": ("采纳某岗位建议原文" if comp.get("origin") == "adopt" else
                        "经办组合/新折中（非任一岗位独立通过）" if comp.get("origin") == "custom" else "—"),
    }


def _decision_conflicts(proposals: list[dict[str, Any]], confs: list[dict[str, Any]],
                        topic: dict[str, Any], decisions: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    out = []
    dropped = [p for p in proposals if p["status"] != "submitted" and p["status"] != "adopted"]
    no_reason = [p["card"]["title"] for p in dropped if not (p.get("decided") or {}).get("reason")]
    for p in proposals:
        if p["status"] == "adopted" and p["card"].get("alternatives"):
            unaddressed = [a for a in p["card"]["alternatives"]]
            decided_alts = (decisions or {}).get("alternatives", {})
            missing = [a for a in unaddressed if decided_alts.get(a) not in ("chosen", "not_chosen")]
            if missing:
                out.append({"code": "E_ALT_UNREASONED",
                            "message": f"采用的建议带 {len(missing)} 条互斥备选未给出采纳/否决理由，不能视为明确决策",
                            "items": missing})
    if confs and any(c["candidate_hash"] != topic.get("candidate_hash") for c in confs):
        out.append({"code": "E_STALE_CONFIRM", "message": "存在确认绑定到旧候选；须让相关岗在同一份最终文字上确认"})
    expected = [r for r in T.RESPONSIBLE_ROLES
                if any(p["role"] == r for p in proposals if p["status"] == "submitted")]
    missing_roles = [r for r in expected if not any(c["role"] == r for c in confs)]
    if expected and missing_roles:
        out.append({"code": "E_NOT_ALL_CONFIRMED",
                    "message": f"最终确认还缺岗位：{', '.join(T.ROLE_NAMES.get(r, r) for r in missing_roles)}",
                    "roles": missing_roles})
    return out


# --------------------------------------------------------------------------- #
# 议题创建与种子
# --------------------------------------------------------------------------- #
def create_topic(actor: dict[str, Any], cid: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """经办针对确切条款/变量/引用发起内部议题。"""
    require_roles(actor, ROLE_OFFICER)
    body = body or {}
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = get_contract_row(conn, cid)
        if c["status"] in ("terminated", "finalized"):
            raise ApiError(409, "CONTRACT_NOT_EDITABLE", f"合同状态 {c['status']} 不能新开议题")
        title = str(body.get("title") or "").strip()
        if not title:
            raise ApiError(422, "VALIDATION", "议题标题不能为空")
        scope = body.get("scope") or {}
        if not isinstance(scope, dict):
            raise ApiError(422, "VALIDATION", "scope 必须是对象")
        tid = new_id("topic")
        ts = now_iso()
        conn.execute(
            "INSERT INTO topics(id,contract_id,title,scope_json,mode,status,created_by,created_at,updated_at,"
            "run_note) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (tid, cid, title, json.dumps(scope, ensure_ascii=False), TOPIC_MODE, "open",
             actor["id"], ts, ts, "所选为独立建议模式：岗位并行写各自建议，经办组稿。"))
        add_fact(conn, cid, "topic_opened", account_id=actor["id"], side="A",
                 detail={"topic_id": tid, "title": title, "mode": TOPIC_MODE, "scope": scope}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return topic_detail(actor, tid)


TOPIC_PAYMENT_TITLE = "付款触发与期限：验收后三十日 / 发货后十日"
TOPIC_CONF_TITLE = "保密义务披露例外（与验收/付款无关，不应被付款议题重核取消）"

PAY_TEXT_ACCEPT = ("2.2 进度款付款触发条件以 ⟦r:cl_def⟧ 项下验收结果确定：验收合格后 ⟦v:payment_days⟧ 内支付已计量进度款 "
                   "⟦v:payment_amount⟧；付款触发、期限与金额均由本条明确约定，不得以发货时点替代验收时点。")
PAY_TEXT_SHIP = ("2.2 进度款在承包人发货后十日内支付已计量进度款 ⟦v:payment_amount⟧；验收不合格部分的款项暂扣，"
                 "验收依据 ⟦r:cl_def⟧ 定义。")
PAY_TEXT_COMPROMISE = ("2.2 进度款以 ⟦r:cl_def⟧ 项下验收合格为唯一付款触发：验收合格后 ⟦v:payment_days⟧ 内支付已计量进度款 "
                       "⟦v:payment_amount⟧；发货仅作为工程界面移交时点，不单独构成付款触发。任何与发货挂钩的先行支付须另行书面确认。")


def set_clock(conn, tid: str, role: str, minutes: int, note: str = "",
              account_id: str | None = None, created_at: str | None = None) -> None:
    ts = created_at or now_iso()
    conn.execute(
        "INSERT INTO topic_clock_events(id,topic_id,role,kind,minutes,note,created_by,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (new_id("clock"), tid, role, "spend", int(minutes), note, account_id, ts))


def _topic_scope(cid: str, clause_id: str, refs: list[str], var_keys: list[str], q: dict | None) -> dict:
    return {"clause_id": clause_id, "reference_clause": (refs[0] if refs else None),
            "variable_keys": var_keys, "q": q or {}}


def open_topic_with_seeds(conn, cid: str, actor: dict[str, Any]) -> str:
    """新建「协商」模板时开启付款议题与保密议题，并预置各岗位独立建议与可推进时间。

    - 付款议题：法务/财务/业务各 10 分钟并行完成（合计可推进 15 分钟：两岗同时 10 + 经办组稿 5），
      多一次组合检查；争议未解则保持待协商，不承诺 15 分钟一定能定。
    - 保密议题：与验收/付款无关，用于演示「不相干议题不因验收定义改动被取消」。
    """
    from .db import ACCOUNTS_SEED

    doc = load_working_doc(conn, cid)
    names = {a["id"]: a["role"] for a in ACCOUNTS_SEED}
    ts = now_iso()
    tid = new_id("topic")
    pay = next((c for c in doc["clauses"] if c["id"] == "cl_pay"), None)
    scope = _topic_scope(cid, "cl_pay", ["cl_def"], ["payment_days", "payment_amount"], {
        "text": (pay or {}).get("text", "")[:80],
        "alternative": "财务主张：验收合格后三十日；业务主张：发货后十日",
        "comparison": "共同方式：法务 10 分钟初稿 + 财务在共同稿上审改 10 分钟 = 20 分钟（改字会使另一岗正在审的依据变化，需重看并等待）；"
                      "独立方式：两岗同时 10 分钟并行 + 经办对不同触发再用 5 分钟形成唯一候选 = 15 分钟，但多一次组合检查。"
                      "时间为可推进任务；若实际争议未解则继续待协商，不承诺一定 15 分钟完成。",
    })
    scope["roles"] = list(T.RESPONSIBLE_ROLES)
    conn.execute(
        "INSERT INTO topics(id,contract_id,title,scope_json,mode,status,created_by,created_at,updated_at,"
        "run_note,run_suspends_clock) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (tid, cid, TOPIC_PAYMENT_TITLE, json.dumps(scope, ensure_ascii=False), TOPIC_MODE, "open",
         actor["id"], ts, ts,
         "独立建议模式：法务/财务/业务并行写各自建议；经办明确选用或调和成完整候选；"
         "不把多个岗位的独立通过自动相加成最终批准。", 1))
    set_clock(conn, tid, "legal", 10, "写初稿：两建议不能拼接，需唯一触发与影响引用", "acc_legal", ts)
    set_clock(conn, tid, "finance", 10, "写初稿：验收后30日付款；并列岗位私密底线（不共享）", "acc_finance", ts)
    set_clock(conn, tid, "approver", 10, "写初稿：发货后10日付款；要求与验收口径不可混用", "acc_approver", ts)
    set_clock(conn, tid, "officer", 5, "组稿：呈现两个相冲条件及影响引用，形成唯一候选", "acc_officer", ts)

    seeds = [
        ("acc_legal", {
            "kind": "concern", "clause_id": "cl_pay", "title": "验收触发与发货触发不得并存",
            "primary": "", "reason": "验收与发货是两种不同的付款触发。财务写“验收后三十日”、业务写“发货后十日”，"
                                      "各自获批不等于可以拼成一份可外发合同：两条并存会产生两个起算点，金额与期限无法对应唯一义务。"
                                      "经办须呈现两个相冲条件及影响引用，选定一个明确触发或形成获准的新折中，再由法务与财务确认同一份文字。",
            "premises": ["payment_days=30"],
            "trigger": "验收合格后", "amount": "1200000",
        }, {
            "bottom_line": "底线：引用 ⟦r:cl_def⟧ 的验收定义不得被删；不接受先行/尾款双触发并存。",
            "tradeoff": "若对方坚持发货触发，必须同时明确验收保留金；不得表述为已同意发货付款。",
            "private_reason": "内部风险敞口与谈判顺序不得外发；此为法务岗位保密理由。",
        }),
        ("acc_finance", {
            "kind": "text", "clause_id": "cl_pay", "title": "验收合格后三十日付款",
            "primary": PAY_TEXT_ACCEPT,
            "alternatives": [
                "验收合格后四十五日内支付已计量进度款 ⟦v:payment_amount⟧。",
                "发货后十日内预付百分之三十，验收合格后三十日内结清余款。",
            ],
            "reason": "财务资金安排以验收为起算点：已计量款项与验收里程碑对应；发货只代表工程/货权界面移交，不等同验收合格。",
            "premises": ["payment_days=30", "payment_trigger=验收合格"],
            "trigger": "验收合格后", "amount": "1200000",
        }, {
            "bottom_line": "底线：金额为已计量进度款 120 万元，不以发货作为先行付款触发；妥协只能调整期限（≤45 日）或增加验收保留金。",
            "private_reason": "内部资金计划只能按验收节点排款；若改成发货触发，现金流缺口约 120 万元且无法对外解释。",
        }),
        ("acc_approver", {
            "kind": "text", "clause_id": "cl_pay", "title": "发货后十日付款",
            "primary": PAY_TEXT_SHIP,
            "alternatives": ["发货后十五日内支付已计量进度款 ⟦v:payment_amount⟧，验收不合格部分暂扣。"],
            "reason": "业务侧以发货作为付款节点（与对方现场口径一致），主张对履约进度更快反馈；需财务确认金额与验收保留处理。",
            "premises": ["payment_days=10", "引用以 cl_def 定义为准不可删"],
            "trigger": "发货后", "amount": "1200000",
        }, {
            "bottom_line": "底线：业务可接受最长期限为发货后十五日，且不得在本议题内改动验收定义本身。",
            "private_reason": "若被对方看到业务底线期限，下一轮会直接压到 15 日，故仅内部可见。",
        }),
    ]
    doc_for_anchor = doc
    for acc_id, card, private in seeds:
        role = names[acc_id]
        c2 = T.build_card(card, contract_id=cid, topic_id=tid, role=role, account_id=acc_id)
        if c2.get("clause_id"):
            target = next((c for c in doc_for_anchor["clauses"] if c["id"] == c2["clause_id"]), None)
            if target:
                c2["original_text"] = target["text"]
        pid = new_id("tprop")
        conn.execute(
            "INSERT INTO topic_proposals(id,topic_id,role,author_id,card_json,private_json,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (pid, tid, role, acc_id, json.dumps(c2, ensure_ascii=False),
             json.dumps(private, ensure_ascii=False), "submitted", ts))
    add_fact(conn, cid, "topic_opened", account_id=actor["id"], side="A",
             detail={"topic_id": tid, "title": TOPIC_PAYMENT_TITLE, "mode": TOPIC_MODE,
                     "seeded_roles": ["legal", "finance", "business"],
                     "clock": {"parallel_minutes": 10, "officer_assembly_minutes": 5,
                               "advanceable_total": 15,
                               "if_unresolved": "continue_pending_negotiation",
                               "honesty_note": "时间为可推进任务，不承诺 15 分钟一定完成"}}, created_at=ts)

    # 保密议题：与付款/验收无关
    tid2 = new_id("topic")
    conf = next((c for c in doc["clauses"] if c["id"] == "cl_conf"), None)
    scope2 = _topic_scope(cid, "cl_conf", [], [], {"text": (conf or {}).get("text", "")[:80],
                                                   "question": "第三方披露例外是否需书面同意"})
    conn.execute(
        "INSERT INTO topics(id,contract_id,title,scope_json,mode,status,created_by,created_at,updated_at,run_note) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (tid2, cid, TOPIC_CONF_TITLE, json.dumps(scope2, ensure_ascii=False), TOPIC_MODE, "open",
         actor["id"], ts, ts, "与付款议题互不相干：验收定义改动不强制重核本议题。"))
    lcard = T.build_card({
        "kind": "concern", "clause_id": "cl_conf", "title": "保密披露需对方书面同意",
        "primary": "", "reason": "保密义务与验收/付款无关；仅在对方请求书面同意披露时由法务评估，不应因付款议题变动而被取消。",
        "premises": [], "trigger": "", "amount": "",
    }, contract_id=cid, topic_id=tid2, role="legal", account_id="acc_legal")
    conn.execute(
        "INSERT INTO topic_proposals(id,topic_id,role,author_id,card_json,private_json,status,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (new_id("tprop"), tid2, "legal", "acc_legal", json.dumps(lcard, ensure_ascii=False),
         json.dumps({"private_reason": "保密议题无付款底线，仅法务负责。"}, ensure_ascii=False),
         "submitted", ts))
    add_fact(conn, cid, "topic_opened", account_id=actor["id"], side="A",
             detail={"topic_id": tid2, "title": TOPIC_CONF_TITLE, "independent_of_payment": True}, created_at=ts)
    return tid


# --------------------------------------------------------------------------- #
# 建议提交 / 撤回 / 经办组稿
# --------------------------------------------------------------------------- #
def _topic_mutable(topic: dict[str, Any]) -> None:
    if topic["status"] in ("confirmed", "closed", "deployed"):
        raise ApiError(409, "TOPIC_CLOSED", "议题已确认/落稿，不能再改；如需修改请另开议题")
    if topic["status"] == "terminated":
        raise ApiError(409, "TOPIC_TERMINATED", "议题已取消")


def _assert_topic_contract(cid: str, tid: str) -> dict[str, Any]:
    conn = connect()
    try:
        topic = _load_topic(conn, tid)
        if topic["contract_id"] != cid:
            raise ApiError(400, "TOPIC_CONTRACT_MISMATCH", "议题不属于该合同")
        c = get_contract_row(conn, cid)
        if c["status"] in ("terminated", "finalized"):
            raise ApiError(409, "CONTRACT_NOT_EDITABLE", f"合同状态 {c['status']}，议题不可修改")
        return topic
    finally:
        conn.close()


def add_topic_proposal(actor: dict[str, Any], tid: str, body: dict[str, Any]) -> dict[str, Any]:
    _require_topic_team(actor)
    if actor["role"] not in T.RESPONSIBLE_ROLES:
        raise ApiError(403, "FORBIDDEN_ROLE", "只有法务/财务/业务负责人（相关岗位）可提交本岗位建议")
    if not isinstance(body, dict):
        raise ApiError(422, "VALIDATION", "建议内容必须是对象")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        topic = _load_topic(conn, tid)
        _topic_mutable(topic)
        cid = topic["contract_id"]
        get_contract_row(conn, cid)
        card = T.build_card(body, contract_id=cid, topic_id=tid, role=actor["role"], account_id=actor["id"])
        if card.get("clause_id") and not card.get("original_text"):
            target = conn.execute("SELECT text FROM clauses WHERE contract_id=? AND id=?",
                                  (cid, card["clause_id"])).fetchone()
            if target is not None:
                card["original_text"] = target["text"]
        if card.get("clause_id"):
            exists = conn.execute("SELECT 1 FROM clauses WHERE contract_id=? AND id=?",
                                  (cid, card["clause_id"])).fetchone()
            if not exists:
                raise ApiError(422, "CLAUSE_NOT_FOUND", f"建议指向的稳定条款不存在：{card['clause_id']}")
        ts = now_iso()
        pid = new_id("tprop")
        conn.execute(
            "INSERT INTO topic_proposals(id,topic_id,role,author_id,card_json,private_json,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (pid, tid, actor["role"], actor["id"], json.dumps(card, ensure_ascii=False),
             json.dumps({"bottom_line": body.get("bottom_line", ""),
                         "tradeoff": body.get("tradeoff", ""),
                         "private_reason": body.get("private_reason", "")}, ensure_ascii=False),
             "submitted", ts))
        conn.execute("UPDATE topics SET updated_at=?, status=CASE WHEN status='pending_confirm' THEN 'open' ELSE status END "
                     "WHERE id=?", (ts, tid))
        add_fact(conn, cid, "topic_proposal_submitted", account_id=actor["id"], side="A",
                 detail={"topic_id": tid, "proposal_id": pid, "role": actor["role"],
                         "clause_id": card.get("clause_id"), "title": card["title"],
                         "mutex_alternatives": len(card.get("alternatives") or [])}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return topic_detail(actor, tid)


def withdraw_topic_proposal(actor: dict[str, Any], pid: str) -> dict[str, Any]:
    _require_topic_team(actor)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        p = conn.execute("SELECT * FROM topic_proposals WHERE id=?", (pid,)).fetchone()
        if p is None:
            raise ApiError(404, "PROPOSAL_NOT_FOUND", pid)
        p = dict(p)
        if p["author_id"] != actor["id"] and actor["role"] != ROLE_APPROVER:
            raise ApiError(403, "FORBIDDEN_ROLE", "只能撤回本岗位本人提交的建议（业务负责人可代为撤回）")
        if p["status"] != "submitted":
            return {"proposal_id": pid, "status": p["status"], "idempotent": True}
        topic = _load_topic(conn, p["topic_id"])
        _topic_mutable(topic)
        ts = now_iso()
        conn.execute("UPDATE topic_proposals SET status='withdrawn', withdrawn_at=? WHERE id=?", (ts, pid))
        conn.execute("UPDATE topics SET updated_at=? WHERE id=?", (ts, p["topic_id"]))
        add_fact(conn, topic["contract_id"], "topic_proposal_withdrawn", account_id=actor["id"], side="A",
                 detail={"topic_id": p["topic_id"], "proposal_id": pid, "role": p["role"]}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return topic_detail(actor, topic["id"])


def _validate_decisions(cards: list[dict[str, Any]], proposals: list[dict[str, Any]], *,
                        adopted_index: int | None, include: list[int],
                        text: str, body: dict[str, Any],
                        adopt_anchor: str = "") -> tuple[dict[str, Any] | None, dict[str, Any], list[dict[str, Any]]]:
    """组稿决策校验：未采建议原因、互斥备选逐条理由、前提共存、禁用改写他人依据。

    返回 (错误, decisions, problems)。
    """
    problems: list[dict[str, Any]] = []
    decisions: dict[str, Any] = {"proposal_reasons": {}, "alternatives": {}, "included": []}
    active = [p for p in proposals if p["status"] == "submitted"]
    chosen_ids = set()
    for idx in include:
        if not (0 <= idx < len(active)):
            problems.append({"code": "E_INCLUDE_INDEX", "message": f"包含的建议序号不存在：{idx}"})
            continue
        chosen_ids.add(active[idx]["id"])
        decisions["included"].append({"proposal_index": idx, "proposal_id": active[idx]["id"],
                                      "role": active[idx]["role"], "title": json.loads(active[idx]["card_json"])["title"]})
    if adopted_index is not None:
        if not (0 <= adopted_index < len(active)):
            problems.append({"code": "E_ADOPT_INDEX", "message": "选用的建议序号不存在"})
            return None, decisions, problems
        card = json.loads(active[adopted_index]["card_json"])
        if card.get("kind") == "concern":
            problems.append({"code": "E_ADOPT_CONCERN", "message": "风险提示类建议不能被『选用』为最终文字，只能用于组稿参考"})
            return None, decisions, problems
        chosen_ids.add(active[adopted_index]["id"])
        decisions["included"].append({"proposal_index": adopted_index,
                                      "proposal_id": active[adopted_index]["id"],
                                      "role": active[adopted_index]["role"],
                                      "title": card["title"]})
    # 未采建议必须保有原因
    reasons = body.get("proposal_reasons") or {}
    if not isinstance(reasons, dict):
        problems.append({"code": "E_DECISION_BAD", "message": "proposal_reasons 必须是 建议ID→原因 的对象"})
        reasons = {}
    for p in active:
        if p["id"] in chosen_ids:
            continue
        reason = str(reasons.get(p["id"], "")).strip()
        if not reason:
            card = json.loads(p["card_json"])
            problems.append({"code": "E_DECISION_REASON", "proposal_id": p["id"],
                             "message": f"未采建议「{card['title']}」（{T.ROLE_NAMES.get(p['role'], p['role'])}）必须保留未采原因"})
        else:
            decisions["proposal_reasons"][p["id"]] = reason
    # 采用的建议带互斥备选：逐条给出采纳/否决理由
    adopted_card = None
    if adopted_index is not None:
        adopted_card = json.loads(active[adopted_index]["card_json"])
        alt_dec = body.get("alternative_decisions") or {}
        if adopted_card.get("alternatives"):
            if not isinstance(alt_dec, dict):
                problems.append({"code": "E_DECISION_BAD", "message": "alternative_decisions 必须是 文字→{decision,reason} 的对象"})
                alt_dec = {}
            for alt in adopted_card["alternatives"]:
                entry = alt_dec.get(alt) or {}
                d = entry.get("decision")
                if d not in ("chosen", "not_chosen"):
                    problems.append({"code": "E_ALT_UNREASONED",
                                     "message": f"互斥备选「{alt[:40]}…」必须给出采纳/否决（chosen/not_chosen）"})
                    continue
                if not str(entry.get("reason", "")).strip():
                    problems.append({"code": "E_ALT_UNREASONED",
                                     "message": f"互斥备选「{alt[:40]}…」必须记录理由"})
                if d == "chosen" and alt not in text:
                    problems.append({"code": "E_ALT_NOT_IN_TEXT",
                                     "message": f"标记为采纳的备选「{alt[:40]}…」并未出现在最终候选文字中（不能只在卡上打勾）"})
                decisions["alternatives"][alt] = {"decision": d, "reason": entry.get("reason", "")}
    # 最终文字必须是所选建议原文的逐字子集；不能改写另一岗位正在审的依据
    for idx in include:
        if not (0 <= idx < len(active)):
            continue
        card = json.loads(active[idx]["card_json"])
        primary = card.get("primary") or ""
        if primary and primary not in text:
            problems.append({"code": "E_TEXT_REWRITE", "proposal_index": idx,
                             "message": "最终候选没有逐字包含所选建议原文；若改字，会改变该岗位正在审的依据，需让该岗位重看"})
    if adopted_card:
        anchor = adopt_anchor or text
        if adopted_card.get("primary") and adopted_card["primary"] not in anchor:
            problems.append({"code": "E_TEXT_REWRITE",
                             "message": "选用的建议原文与最终候选的关系不是逐字包含（实际发生了改写，需说明并让该岗位重看）"})
    return None, decisions, problems


def _premise_issues(premises: list[str], text: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    var_map = {v["key"]: v for v in doc.get("variables", [])}
    out = []
    for prem in premises:
        if "=" not in prem:
            continue
        key, val = (x.strip() for x in prem.split("=", 1))
        v = var_map.get(key)
        if v is None:
            continue
        used = key in P.extract_var_keys(text)
        if str(v.get("value")) != val:
            out.append({"code": "E_PREMISE_MISMATCH", "severity": "error" if used else "warning",
                        "variable": key, "premise": val, "current": v.get("value"),
                        "message": f"建议/候选前提要求 {key}={val}，工作稿当前为 {v.get('value')}{v.get('unit','')}"
                                   + ("；该变量在候选文字中使用，不能成立" if used else "（变量未在文字中使用，仅作假设记录）")})
    return out


def assemble_topic(actor: dict[str, Any], tid: str, body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    body = body or {}
    mode = body.get("mode", "custom")
    if mode not in ("adopt", "custom"):
        raise ApiError(422, "BAD_MODE", "组稿模式必须是 adopt（明确选用某建议）或 custom（经办调和成新候选）")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        topic = _load_topic(conn, tid)
        _topic_mutable(topic)
        cid = topic["contract_id"]
        get_contract_row(conn, cid)
        doc = load_working_doc(conn, cid)
        proposals = _proposals(conn, tid)
        active = [p for p in proposals if p["status"] == "submitted"]
        if not active:
            raise ApiError(422, "NO_PROPOSALS", "没有可组稿的独立建议")
        cards = [json.loads(p["card_json"]) for p in active]
        if mode == "adopt":
            idx = body.get("adopted_index")
            if not isinstance(idx, int):
                raise ApiError(422, "VALIDATION", "adopt 模式必须提供 adopted_index")
            adopted_index, include = idx, [idx]
            cand_text = cards[idx].get("primary") or ""
            origin = "adopt"
        else:
            adopted_index = None
            include = body.get("include") if isinstance(body.get("include"), list) else []
            if not include:
                raise ApiError(422, "VALIDATION", "custom 模式必须提供 include（逐字采用哪些建议原文）")
            cand_text = str(body.get("text") or "").strip()
            if not cand_text:
                raise ApiError(422, "VALIDATION", "custom 模式必须提供最终候选文字 text")
            origin = "custom"
        text = str(cand_text).strip()
        # custom 模式：若最终文字逐字包含某岗位建议原文，则视该岗位原文为被采用基底（不用其建议卡替代确认）
        included_cards = [cards[i] for i in include if 0 <= i < len(cards)]
        base_keys = set()
        for card in included_cards:
            prim = (card.get("primary") or "").strip()
            if prim and prim in text:
                n = text.count(prim)
                base_keys.add((card.get("clause_id") or "", " ".join(prim.split())))
        adopt_anchor = text
        if mode == "adopt" and isinstance(body.get("text"), str) and body["text"].strip():
            adopt_anchor = body["text"].strip()
        decided_none, decisions, decision_problems = _validate_decisions(
            cards, proposals, adopted_index=adopted_index, include=include, text=text, body=body,
            adopt_anchor=adopt_anchor)
        dep_problems = T.deployment_problems(cards, doc, adopted_index, include)
        premises = [str(x) for x in (body.get("premises") or [])]
        premise_issues = _premise_issues(premises, text, doc)
        blocked = T.blocked_variables(text, doc)
        refs = P.extract_ref_ids(text)
        clause_ids = {c["id"] for c in doc["clauses"]}
        dead_refs = [r for r in refs if r not in clause_ids]
        problems = decision_problems + dep_problems
        if blocked:
            problems.append({"code": "E_BLOCKED_VAR", "details": blocked,
                             "message": "最终候选使用了未定义或金额/期限取值不完整的变量，不能形成唯一义务"})
        if dead_refs:
            problems.append({"code": "E_DEAD_REF", "refs": dead_refs,
                             "message": "最终候选引用已不存在的条款定义（可能定义被删），需相关岗位重看"})
        for issue in premise_issues:
            if issue["severity"] == "error":
                problems.append(issue)
        # 组合层级：同一变量被不同岗位要求不同取值（前提不能共存）→ 显式冲突，不自动相加
        analysis_now = T.analyze(cards, doc)
        include_idx = {i for i in (include or []) if 0 <= i < len(cards)}
        if adopted_index is not None:
            include_idx = {adopted_index}
        for pc in analysis_now["premise_conflicts"]:
            claims = pc.get("claims") or {}
            vals_by_title = {v: [p["title"] for p in ps] for v, ps in claims.items()}
            var_declared = {p.split("=", 1)[1].strip() for p in premises
                            if "=" in p and p.split("=", 1)[0].strip() == pc["variable"]}
            matched_text = [v for v in claims if v and v in text]
            chosen_vals = var_declared | set(matched_text)
            involved = {p["index"] for ps in claims.values() for p in ps}
            included_vals = {v for v, ps in claims.items() for p in ps if p["index"] in include_idx}
            if len(chosen_vals) <= 1 and len(included_vals) <= 1:
                # 组稿已明确唯一的取值前提，且没有把两个不同前提的原文同时装进候选
                continue
            problems.append({"code": "E_PREMISE_NOT_COEXIST", "variable": pc["variable"],
                             "values": vals_by_title,
                             "message": pc["message"] + "；组稿须明确选用哪个前提并解释另一岗位建议如何处理"})
        for cc in analysis_now["clause_conflicts"]:
            if any(q.get("clause_id") == cc.get("clause_id") for q in problems):
                continue
            involved = {p["index"] for p in cc.get("proposals", []) if "index" in p}
            if involved and not (involved <= include_idx):
                problems.append({"code": "E_CLAUSE_NOT_COEXIST", "clause_id": cc.get("clause_id"),
                                 "message": cc["message"]})
        if problems:
            raise ApiError(409, "TOPIC_ASSEMBLY_CONFLICT",
                           "组稿存在冲突/前提不能共存/决策未留原因：未形成候选，已保留各岗位原始建议",
                           details={"problems": problems, "analysis": T.analyze(cards, doc)})
        h = T.candidate_hash(text)
        base_cards = [c for c in cards if (c.get("clause_id") or "", " ".join((c.get("primary") or "").split())) in base_keys]
        comp = {"origin": origin, "includes": decisions["included"], "base_cards": base_cards,
                "premises": premises, "alternative_decisions": decisions["alternatives"],
                "proposal_reasons": decisions["proposal_reasons"],
                "scope": {"clause_id": cards[include[0]].get("clause_id") or _scope_json(topic).get("clause_id"),
                          "reference_clause": _scope_json(topic).get("reference_clause"),
                          "variable_keys": _scope_json(topic).get("variable_keys") or []},
                "analysis_snapshot": {"clause_conflicts": len(T.analyze(cards, doc)["clause_conflicts"]),
                                     "premise_conflicts": len(T.analyze(cards, doc)["premise_conflicts"]),
                                     "amount_conflicts": len(T.analyze(cards, doc)["amount_conflicts"])},
                "assembled_by": actor["id"], "assembled_at": now_iso()}
        ts = now_iso()
        conn.execute(
            "UPDATE topics SET candidate_text=?, candidate_hash=?, composition_json=?, decisions_json=?, "
            "candidate_created_at=?, status='pending_confirm', updated_at=?, adopt_suggestion_id=? WHERE id=?",
            (text, h, json.dumps(comp, ensure_ascii=False), json.dumps(decisions, ensure_ascii=False),
             ts, ts, active[include[0]]["id"] if mode == "adopt" else None, tid))
        # 候选一变，旧确认全部失效（不能拿旧哈希上的确认混算）
        conn.execute("UPDATE topic_confirmations SET revoked_at=? WHERE topic_id=? AND revoked_at IS NULL", (ts, tid))
        add_fact(conn, cid, "topic_candidate_assembled", account_id=actor["id"], side="A",
                 detail={"topic_id": tid, "candidate_hash": h[:12], "origin": origin,
                         "included_roles": [active[i]["role"] for i in include if 0 <= i < len(active)],
                         "not_chosen": len(decisions["proposal_reasons"]),
                         "alternatives_decided": len(decisions["alternatives"]),
                         "trigger_choice": cards[include[0]].get("trigger") if include else None,
                         "amount_claims": T.analyze(cards, doc)["amount_claims"],
                         "extra_combination_check": True}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return topic_detail(actor, tid)


# --------------------------------------------------------------------------- #
# 相关岗位在同一份最终文字上确认
# --------------------------------------------------------------------------- #
def confirm_topic(actor: dict[str, Any], tid: str, body: dict[str, Any]) -> dict[str, Any]:
    _require_topic_team(actor)
    if actor["role"] not in T.RESPONSIBLE_ROLES:
        raise ApiError(403, "FORBIDDEN_ROLE", "只有法务/财务/业务负责人（相关岗位）可对最终候选确认")
    decision = (body or {}).get("decision", "accept")
    if decision not in ("accept", "reject"):
        raise ApiError(422, "VALIDATION", "确认决定必须是 accept 或 reject")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        topic = _load_topic(conn, tid)
        _topic_mutable(topic)
        if not topic.get("candidate_hash"):
            raise ApiError(409, "NO_CANDIDATE", "议题尚未形成最终候选，不能确认")
        comp0 = _composition_json(topic)
        required = _required_roles(comp0, _active_proposals(conn, tid))
        mine = [p for p in _active_proposals(conn, tid) if p["role"] == actor["role"]]
        if actor["role"] not in required:
            raise ApiError(403, "ROLE_NOT_REQUIRED",
                           f"当前岗位（{T.ROLE_NAMES.get(actor['role'])}）不是这份最终文字的相关岗"
                           f"（相关岗：{', '.join(T.ROLE_NAMES.get(r, r) for r in required)}）；"
                           "不能对与自己无关的文字确认，也不能代替相关岗扩大确认范围")
        h = topic["candidate_hash"]
        comp = _composition_json(topic)
        scope = {
            "topic_id": tid, "candidate_hash": h,
            "text": topic.get("candidate_text") or "",
            "clause_id": (comp.get("scope") or {}).get("clause_id"),
            "reference_clause": (comp.get("scope") or {}).get("reference_clause"),
            "premises": comp.get("premises") or [],
            "origin": comp.get("origin"),
            "note": "确认范围仅指本议题最终被采用的文字与必要前提，不等于全约接受，也不等于主任务批准",
        }
        # 同一岗位对同一哈希只保留一条有效记录
        existing = conn.execute(
            "SELECT * FROM topic_confirmations WHERE topic_id=? AND role=? AND candidate_hash=? "
            "AND revoked_at IS NULL ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (tid, actor["role"], h)).fetchone()
        if existing and existing["decision"] == decision:
            conn.commit()
            return {"confirmation": dict(existing), "idempotent": True, "topic": topic_detail(actor, tid)}
        if existing:
            conn.execute("UPDATE topic_confirmations SET revoked_at=? WHERE id=?", (now_iso(), existing["id"]))
        cid_conf = new_id("tconf")
        ts = now_iso()
        conn.execute(
            "INSERT INTO topic_confirmations(id,topic_id,role,account_id,candidate_hash,scope_json,decision,comment,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (cid_conf, tid, actor["role"], actor["id"], h, json.dumps(scope, ensure_ascii=False),
             decision, (body or {}).get("comment", ""), ts))
        conn.execute("UPDATE topics SET updated_at=? WHERE id=?", (ts, tid))
        cid = topic["contract_id"]
        add_fact(conn, cid, "topic_role_confirmed" if decision == "accept" else "topic_role_rejected",
                 account_id=actor["id"], side="A",
                 detail={"topic_id": tid, "candidate_hash": h[:12], "role": actor["role"],
                         "scope_text": (topic.get("candidate_text") or "")[:120],
                         "scope_premises": comp.get("premises") or []}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    d = topic_detail(actor, tid)
    return {"confirmation": {"id": cid_conf, "role": actor["role"], "candidate_hash": h, "decision": decision},
            "topic": d}


# --------------------------------------------------------------------------- #
# 议题确认完成 / 预览 / 写入工作稿 / 重核
# --------------------------------------------------------------------------- #
def close_topic(actor: dict[str, Any], tid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        topic = _load_topic(conn, tid)
        if topic["status"] == "confirmed":
            conn.commit()
            return {"topic_id": tid, "status": "confirmed", "idempotent": True}
        _topic_mutable(topic)
        if topic.get("pending_rerun"):
            raise ApiError(409, "TOPIC_NEEDS_RERUN", "议题需要重核：被引用的定义/条款已变化，请重新确认后再完成")
        if not topic.get("candidate_hash"):
            raise ApiError(409, "NO_CANDIDATE", "尚未形成最终候选")
        confs = _confirmations(conn, tid)
        comp = _composition_json(topic)
        expected = _required_roles(comp, _active_proposals(conn, tid))
        missing = [r for r in expected if not any(c["role"] == r and c["decision"] == "accept"
                                                     and c["candidate_hash"] == topic["candidate_hash"]
                                                     for c in confs)]
        if missing:
            raise ApiError(409, "NOT_ALL_CONFIRMED",
                           f"相关岗位尚未在同一份最终文字上确认：{', '.join(T.ROLE_NAMES.get(r, r) for r in missing)}",
                           details={"missing_roles": missing, "candidate_hash": topic["candidate_hash"]})
        decisions = _decisions_json(topic)
        conflicts = _decision_conflicts(_shape_proposals(conn, tid), confs, topic, decisions)
        if conflicts:
            raise ApiError(409, "DECISION_INCOMPLETE", "决策不完整（互斥备选/未采原因/确认哈希不一致）",
                           details={"conflicts": conflicts})
        ts = now_iso()
        conn.execute("UPDATE topics SET status='confirmed', closed_at=?, closed_by=?, updated_at=? WHERE id=?",
                     (ts, actor["id"], ts, tid))
        add_fact(conn, topic["contract_id"], "topic_confirmed", account_id=actor["id"], side="A",
                 detail={"topic_id": tid, "candidate_hash": topic["candidate_hash"][:12],
                         "confirmed_roles": [c["role"] for c in confs if c["candidate_hash"] == topic["candidate_hash"]],
                         "note": "相关岗确认只覆盖本议题文字与前提；外发仍走主任务批准与对方完整接受"}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return topic_detail(actor, tid)


def _shape_proposals(conn, tid: str) -> list[dict[str, Any]]:
    names = _names(conn)
    out = []
    decisions = None
    for p in _proposals(conn, tid):
        out.append({"id": p["id"], "role": p["role"], "role_name": T.ROLE_NAMES.get(p["role"]),
                    "author_id": p["author_id"], "author_name": names.get(p["author_id"], ""),
                    "status": p["status"], "created_at": p["created_at"],
                    "withdrawn_at": p["withdrawn_at"], "card": json.loads(p["card_json"])})
    return out


def _recheck_after_contract_change(conn, cid: str, clid: str, title: str | None,
                                   text: str | None) -> list[str]:
    """显式引用/目标改动 -> 依赖它的议题重核；互不相干议题不动。"""
    affected: list[str] = []
    rows = conn.execute("SELECT * FROM topics WHERE contract_id=?", (cid,)).fetchall()
    now = now_iso()
    for r in rows:
        topic = dict(r)
        if topic["status"] in ("terminated",):
            continue
        scope = _scope_json(topic)
        comp = _composition_json(topic)
        refs = [scope.get("reference_clause")]
        refs += [x for x in (scope.get("variable_keys") or [])]
        comp_clause = (comp.get("scope") or {}).get("clause_id")
        hits = clid in {x for x in refs if x} or scope.get("clause_id") == clid or comp_clause == clid
        if not hits and topic.get("candidate_text"):
            # 候选文字显式引用被改条款也算依赖
            hits = clid in P.extract_ref_ids(topic["candidate_text"])
        if not hits:
            continue
        affected.append(topic["id"])
        reason = (f"条款 {clid}「{title or ''}」被修改/删除，依赖它的议题需重核："
                  "确认范围是最终文字与必要前提，依据变化后旧确认不能自动沿用")
        if topic.get("candidate_hash"):
            conn.execute("UPDATE topic_confirmations SET revoked_at=? WHERE topic_id=? AND revoked_at IS NULL",
                         (now, topic["id"]))
        prev_status = topic["status"]
        conn.execute("UPDATE topics SET pending_rerun=1, rerun_reason=?, previous_status=?, status='needs_rerun', "
                     "updated_at=? WHERE id=?", (reason, prev_status, now, topic["id"]))
        add_fact(conn, cid, "topic_recheck_required", account_id=None, side="A",
                 detail={"topic_id": topic["id"], "changed_clause": clid, "reason": reason}, created_at=now)
    return affected


def clear_topic_rerun(actor: dict[str, Any], tid: str, note: str = "") -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        topic = _load_topic(conn, tid)
        if not topic.get("pending_rerun"):
            conn.commit()
            return {"topic_id": tid, "pending_rerun": 0, "idempotent": True}
        ts = now_iso()
        restore = topic.get("previous_status") or ("pending_confirm" if topic.get("candidate_hash") else "open")
        conn.execute("UPDATE topics SET pending_rerun=0, rerun_reason='', previous_status=NULL, status=?, "
                     "updated_at=? WHERE id=?", (restore, ts, tid))
        add_fact(conn, topic["contract_id"], "topic_recheck_done", account_id=actor["id"], side="A",
                 detail={"topic_id": tid, "note": note or "经办确认已在最新依据上重核；相关岗位需重新确认"},
                 created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return topic_detail(actor, tid)


def deploy_topic(actor: dict[str, Any], tid: str) -> dict[str, Any]:
    require_roles(actor, ROLE_OFFICER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        topic = _load_topic(conn, tid)
        if topic["status"] in ("deployed", "closed"):
            conn.commit()
            return {"topic_id": tid, "deployed": True, "idempotent": True}
        if topic["status"] != "confirmed":
            raise ApiError(409, "TOPIC_NOT_CONFIRMED", "议题尚未由全部相关岗在同一最终文字上确认，不能写入工作稿")
        cid = topic["contract_id"]
        c = get_contract_row(conn, cid)
        if c["status"] in ("terminated", "finalized"):
            raise ApiError(409, "CONTRACT_NOT_EDITABLE", f"合同状态 {c['status']}")
        if topic.get("pending_rerun"):
            raise ApiError(409, "TOPIC_NEEDS_RERUN", "议题需要重核，不能落稿")
        doc = load_working_doc(conn, cid)
        proposals = _active_proposals(conn, tid)
        cards = [json.loads(p["card_json"]) for p in proposals]
        comp = _composition_json(topic)
        include = [i.get("proposal_index") for i in comp.get("includes") or [] if i.get("proposal_index") is not None]
        adopted_index = (include[0] if comp.get("origin") == "adopt" and include else None)
        text = topic.get("candidate_text") or ""
        if not text:
            raise ApiError(409, "NO_CANDIDATE", "没有可写入的候选文字")
        base_cards = comp.get("base_cards") or []
        if comp.get("origin") == "custom" and base_cards:
            incl: list[int] = []
            for bc in base_cards:
                for i, c in enumerate(cards):
                    if i not in incl and json.dumps(c, sort_keys=True, ensure_ascii=False) ==                             json.dumps(bc, sort_keys=True, ensure_ascii=False):
                        incl.append(i)
                        break
            problems = T.deployment_problems(cards, doc, None, incl)
        else:
            problems = T.deployment_problems(cards, doc, adopted_index, include if comp.get("origin") == "custom" else None)
        premise_issues = [x for x in _premise_issues(comp.get("premises") or [], text, doc)
                          if x["severity"] == "error"]
        blocked = T.blocked_variables(text, doc)
        clause_id = (comp.get("scope") or {}).get("clause_id") or "cl_pay"
        if clause_id not in {x["id"] for x in doc["clauses"]}:
            raise ApiError(409, "DEPLOY_TARGET_GONE", f"候选要写入的稳定条款 {clause_id} 已不存在，需重新组稿")
        if problems or premise_issues or blocked:
            raise ApiError(409, "TOPIC_DEPLOY_CONFLICT",
                           "写入工作稿会改变其它岗位正在审的依据或前提不成立：已保留原稿，需重看后再组稿",
                           details={"problems": problems + premise_issues,
                                    "blocked_variables": blocked})
        ts = now_iso()
        if "⟦r:cl_def⟧" not in text:
            _open_breach(conn, tid, cid, "text_removed_reference",
                         "候选文字删除了对验收定义 ⟦r:cl_def⟧ 的引用；收款条款与验收定义脱钩，需记录原因", ts)
        conn.execute("UPDATE clauses SET text=?, updated_at=? WHERE contract_id=? AND id=?",
                     (text, ts, cid, clause_id))
        # 候选若声明变量前提，落稿时同步变量（仅当建议明确要求且取值合法）
        var_updates = {}
        for prem in comp.get("premises") or []:
            if "=" not in prem:
                continue
            key, val = (x.strip() for x in prem.split("=", 1))
            row = conn.execute("SELECT * FROM variables WHERE contract_id=? AND key=?", (cid, key)).fetchone()
            if row is None:
                continue
            var_updates[key] = {"old": row["value"], "new": val}
            conn.execute("UPDATE variables SET value=?, updated_at=? WHERE contract_id=? AND key=?",
                         (val, ts, cid, key))
        _mutate_contract(conn, cid)
        deployed_clause = next((x for x in doc["clauses"] if x["id"] == clause_id), {})
        # 落稿后，依赖同一条款的其它议题置待重核；本议题自身已按候选文字处理
        affected = []
        for t2 in _open_topics(conn, cid):
            if t2["id"] == tid:
                continue
            scope = _scope_json(t2)
            comp2 = _composition_json(t2)
            if (scope.get("clause_id") == clause_id or
                    (comp2.get("scope") or {}).get("clause_id") == clause_id):
                affected.append(t2["id"])
                conn.execute("UPDATE topics SET pending_rerun=1, status='needs_rerun', rerun_reason=?, updated_at=? "
                             "WHERE id=?", (f"同一条款 {clause_id} 已被议题落稿修改，需重核", ts, t2["id"]))
        conn.execute("UPDATE topics SET status='deployed', deployed_at=?, deployed_by=?, deployed_clause_id=?, "
                     "updated_at=? WHERE id=?", (ts, actor["id"], clause_id, ts, tid))
        add_fact(conn, cid, "topic_deployed", account_id=actor["id"], side="A",
                 detail={"topic_id": tid, "clause_id": clause_id, "candidate_hash": topic["candidate_hash"][:12],
                         "variables_updated": var_updates,
                         "note": "议题文字已写入工作稿；工作代次变化使既有业务批准失效，外发仍需重新走主任务批准"},
                 created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return topic_detail(actor, tid)


def _open_breach(conn, tid: str, cid: str, kind: str, message: str, ts: str) -> None:
    """经办落稿/组稿造成的口径松动：不是静默成功，而是打开一条可检索的偏差记录。"""
    row = conn.execute("SELECT * FROM topics WHERE id=?", (tid,)).fetchone()
    try:
        rec = json.loads(row["recheck_json"] or "[]") if row else []
    except (json.JSONDecodeError, TypeError):
        rec = []
    if not isinstance(rec, list):
        rec = []
    rec.append({"kind": kind, "message": message, "at": ts, "opened_by": "officer",
                "requires": "相关岗在下一轮同一最终文字上确认或由业务负责人裁决"})
    conn.execute("UPDATE topics SET open_breach=1, recheck_json=? WHERE id=?",
                 (json.dumps(rec, ensure_ascii=False), tid))
    add_fact(conn, cid, "topic_open_breach", account_id=None, side="A",
             detail={"topic_id": tid, "kind": kind, "message": message}, created_at=ts)


def _open_topics(conn, cid: str) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM topics WHERE contract_id=? AND status!='terminated' ORDER BY created_at, rowid",
        (cid,)).fetchall()]


# --------------------------------------------------------------------------- #
# 共享建议导出 / 外发候选预览 / 外部回稿与内部建议双来源 / 主任务批准隔离
# --------------------------------------------------------------------------- #
def export_topic(actor: dict[str, Any], tid: str) -> dict[str, Any]:
    """可共享给相关岗位的建议文字与理由（明确不含任何岗位私密理由/底线）。"""
    _require_topic_team(actor)
    conn = connect()
    try:
        topic = _load_topic(conn, tid)
        d = topic_detail(actor, tid)
        shared = []
        for p in d["proposals"]:
            card = p["card"]
            shared.append({"role": card.get("role"), "role_name": p["role_name"],
                           "title": card.get("title"), "kind": card.get("kind"),
                           "clause_id": card.get("clause_id"),
                           "primary": card.get("primary"), "alternatives": card.get("alternatives") or [],
                           "reason": card.get("reason"), "premises": card.get("premises") or [],
                           "trigger": card.get("trigger"), "amount": card.get("amount"),
                           "status": p["status"]})
        payload = {
            "export": "shared-proposals-only",
            "topic": {"id": tid, "title": topic["title"], "contract_id": topic["contract_id"],
                      "scope": _scope_json(topic), "mode": topic["mode"]},
            "proposals": shared,
            "candidate": None if not topic.get("candidate_hash") else {
                "text": topic.get("candidate_text"),
                "hash": topic.get("candidate_hash"),
                "premises": _composition_json(topic).get("premises") or [],
                "origin": _composition_json(topic).get("origin"),
            },
            "privacy_notice": "本文件只含各岗位可共享的主张、理由与前提；不含岗位私密底线、取舍顺序或内部风险表述。",
        }
        return payload
    finally:
        conn.close()


def topic_outbound_preview(actor: dict[str, Any], tid: str) -> dict[str, Any]:
    """最终外发预览：当前真正会外发的文字（工作稿）与议题候选分开展示。"""
    require_roles(actor, ROLE_OFFICER, ROLE_APPROVER)
    conn = connect()
    try:
        topic = _load_topic(conn, tid)
        cid = topic["contract_id"]
        c = get_contract_row(conn, cid)
        doc = load_working_doc(conn, cid)
        rendered = {r["id"]: r["text"] for r in P.render_doc(doc)}
        clause = next((x for x in doc["clauses"] if x["id"] == (topic.get("deployed_clause_id") or
                                                               (_composition_json(topic).get("scope") or {}).get("clause_id")
                                                               or (_scope_json(topic).get("clause_id")))), None)
        approval = _approved_for_current(conn, c, doc)
        inbound = [dict(r) for r in conn.execute(
            "SELECT * FROM packages WHERE contract_id=? AND direction='inbound' AND status='sent' "
            "ORDER BY created_at DESC, rowid DESC", (cid,)).fetchall()]
        topics = _open_topics(conn, cid)
        confirmed = _confirmations(conn, tid)
        comp0 = _composition_json(topic)
        expected = _required_roles(comp0, _active_proposals(conn, tid))
        all_confirmed = bool(topic.get("candidate_hash")) and all(
            any(x["role"] == r and x["decision"] == "accept" and x["candidate_hash"] == topic["candidate_hash"]
                for x in confirmed) for r in expected)
        candidate = _candidate_public(topic)
        in_draft = bool(candidate and clause and candidate["text"] == clause.get("text"))
        pending_topics = []
        for t2 in topics:
            if t2["id"] == tid:
                continue
            pending_topics.append({"id": t2["id"], "title": t2["title"], "status": t2["status"],
                                   "pending_rerun": t2["pending_rerun"],
                                   "rerun_reason": t2["rerun_reason"],
                                   "has_candidate": bool(t2.get("candidate_hash")),
                                   "candidate_confirmed": bool(t2.get("candidate_hash")) and all(
                                       any(x["role"] == r and x["decision"] == "accept" and
                                           x["candidate_hash"] == t2["candidate_hash"]
                                           for x in _confirmations(conn, t2["id"]))
                                       for r in [p["role"] for p in _active_proposals(conn, t2["id"])])})
        warnings = []
        if topic["status"] in ("open", "assembling", "pending_confirm", "needs_rerun", "confirmed"):
            warnings.append("议题未完成/刚确认：内部未完建议与未确认候选不会自动并入已发稿；本预览外发文字以工作稿为准。")
        if candidate and not in_draft:
            warnings.append("议题候选尚未写入工作稿，因此不在当前外发文字中。")
        if topic.get("pending_rerun"):
            warnings.append("议题待重核：引用/定义已变化，旧确认不自动沿用外部稿。")
        if not approval:
            warnings.append("当前工作稿没有匹配的业务批准：外发仍走主任务批准。")
        if inbound:
            warnings.append("对方回稿与内部建议同时存在：两来源分别保留；对方回稿未经过内部确认前不改变当前外发候选。")
        return {
            "topic_id": tid,
            "contract": {"id": cid, "status": c["status"], "work_revision": c["work_revision"]},
            "outbound_text": rendered.get(clause["id"]) if clause else None,
            "outbound_raw": clause.get("text") if clause else None,
            "outbound_clause_id": clause["id"] if clause else None,
            "topic_candidate": candidate,
            "candidate_in_draft": in_draft,
            "topic_status": topic["status"],
            "topic_all_roles_confirmed": all_confirmed,
            "approval": {"present": bool(approval), "review_id": approval["id"] if approval else None,
                         "work_revision": c["work_revision"]},
            "blocked_by_approval": not bool(approval),
            "internal_unfinished": topic["status"] not in ("confirmed", "deployed"),
            "external_reply_pending": bool(inbound),
            "external_replys": [{"package_id": p["id"], "format": p["format"], "created_at": p["created_at"]}
                                for p in inbound[:5]],
            "other_topics": pending_topics,
            "warnings": warnings,
            "privacy_notice": "预览不含任何岗位私密底线；对方也看不到内部理由。",
        }
    finally:
        conn.close()


def sync_topics_after_external_reply(conn, cid: str, pid: str, ts: str) -> None:
    """对方回稿到达：保留外部来源，内部未完建议不并入已发稿；记录双来源待处置。"""
    for t in _open_topics(conn, cid):
        try:
            rec = json.loads(t.get("recheck_json") or "[]")
        except json.JSONDecodeError:
            rec = []
        if not isinstance(rec, list):
            rec = []
        rec.append({"kind": "external_reply_arrived", "package_id": pid, "at": ts,
                    "note": "外部回稿与内部未完建议同时存在：分别保留，不把内部妥协当成对方同意"})
        conn.execute("UPDATE topics SET recheck_json=?, updated_at=? WHERE id=?",
                     (json.dumps(rec, ensure_ascii=False), ts, t["id"]))


def sync_topics_to_outbound(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    """定稿/外发前：列出未完成议题，明确其文字不进入已发稿；不阻断主任务。"""
    conn = connect()
    try:
        topics = _open_topics(conn, cid)
        pending = [{"id": t["id"], "title": t["title"], "status": t["status"],
                    "pending_rerun": t["pending_rerun"],
                    "has_candidate": bool(t.get("candidate_hash"))} for t in topics
                   if t["status"] not in ("confirmed", "deployed")]
        for t in topics:
            if t["status"] not in ("confirmed", "deployed"):
                add_fact(conn, cid, "topic_not_merged", account_id=actor["id"], side="A",
                         detail={"topic_id": t["id"], "status": t["status"],
                                 "note": "内部议题未完成，其文字未并入外发/定稿稿；内部妥协不等对方同意"}, created_at=now_iso())
        conn.commit()
        return {"pending_topics": pending, "count": len(pending)}
    finally:
        conn.close()


def _check_topic_scope(actor: dict[str, Any], tid: str, clone: bool) -> None:
    """题面：不能用议题内的独立通过替代主任务法务结论/业务批准。"""
    conn = connect()
    try:
        topic = _load_topic(conn, tid)
    finally:
        conn.close()
    side_conn = connect()
    try:
        add_fact(side_conn, topic["contract_id"], "topic_scoped_approval_attempt",
                 account_id=actor["id"], side="A",
                 detail={"topic_id": tid, "endpoint": "legal" if clone else "approve",
                         "note": "议题确认不能替代整稿法务结论/业务批准"})
        side_conn.commit()
    finally:
        side_conn.close()
    raise ApiError(409, "TOPIC_SCOPE_NOT_SUBSTITUTE",
                   "议题内相关岗的确认只覆盖该议题最终文字与前提；不能替代主任务的整稿结论/业务批准，"
                   "也不能把各岗独立通过自动相加成最终批准。请对整稿另行提交审核与批准。",
                   details={"topic_id": tid, "candidate_hash": topic.get("candidate_hash")})


def offboard_role(actor: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    require_roles(actor, ROLE_APPROVER)
    account_id = (body or {}).get("account_id") or ""
    reason = (body or {}).get("reason") or "岗位离职，权限回收"
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            raise ApiError(404, "ACCOUNT_NOT_FOUND", account_id)
        row = dict(row)
        if row["role"] not in T.RESPONSIBLE_ROLES:
            raise ApiError(422, "CANNOT_OFFBOARD", "仅对法务/财务/业务负责人岗位做离职权限回收演示")
        if row["id"] == actor["id"]:
            _audit(actor, "offboard_role", "blocked_self", {"target": account_id})
            raise ApiError(400, "OFFBOARD_SELF", "不能回收自己的权限")
        if row.get("active", 1) == 0:
            conn.commit()
            return {"account_id": account_id, "active": 0, "idempotent": True}
        ts = now_iso()
        conn.execute("UPDATE accounts SET active=0, offboarded_at=?, offboard_reason=? WHERE id=?",
                     (ts, reason, account_id))
        conn.execute("INSERT INTO audit_log(id,account_id,action,result,detail_json,at) VALUES (?,?,?,?,?,?)",
                     (new_id("audit"), actor["id"], "offboard_role", "ok",
                      json.dumps({"target": account_id, "role": row["role"], "reason": reason},
                                 ensure_ascii=False), ts))
        affected = sorted({dict(r)["contract_id"] for r in conn.execute(
            "SELECT t.contract_id FROM topic_proposals p JOIN topics t ON t.id=p.topic_id "
            "WHERE p.author_id=?", (account_id,)).fetchall()})
        ts2 = now_iso()
        conn.execute("UPDATE topic_confirmations SET revoked_at=? WHERE role=? AND revoked_at IS NULL",
                     (ts2, row["role"]))
        for cid in affected:
            add_fact(conn, cid, "role_offboarded", account_id=actor["id"], side="A",
                     detail={"offboarded_account": account_id, "role": row["role"],
                             "retained": "既有建议与可共享理由保留在岗位档案；岗位私密理由随账号离岗不可再经接口读取",
                             "note": "该岗位不能再读取或确认任何议题；未完成的确认无效，需由接任岗位重新确认"},
                     created_at=ts)
        conn.commit()
        return {"account_id": account_id, "role": row["role"], "active": 0, "offboarded_at": ts,
                "reason": reason, "affected_contracts": affected}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def external_audit_lookup(actor: dict[str, Any], target: str, keyword: str,
                          tid: str | None = None) -> dict[str, Any]:
    """对方/任何非内部账号尝试从外部接口/导出附注/错误信息探查岗位私密底线：记录并拒绝。"""
    _audit(actor, "external_private_probe", "denied_by_visibility",
           {"target": target, "keyword": keyword, "topic_id": tid, "supplied_by": "client"})
    raise ApiError(403, "PRIVATE_NOT_VISIBLE",
                   "岗位私密理由/让步底线只对提出该建议的岗位本人、经办和责任审批人可见；"
                   "对方账号与其他内部岗位都不能从议题详情、导出附注、被删批注或错误信息中读到。",
                   details={"requested": target, "keyword_present": bool(str(keyword).strip()),
                            "audit": "denied_probe_logged", "not_a_search_api": True})


def list_topics(actor: dict[str, Any], cid: str) -> list[dict[str, Any]]:
    conn = connect()
    try:
        get_contract_row(conn, cid)
        if actor["role"] == ROLE_COUNTER:
            raise ApiError(403, "FORBIDDEN_ROLE", "外部账号不能读取内部议题")
        names = _names(conn)
        out = []
        now = now_iso()
        for r in conn.execute("SELECT * FROM topics WHERE contract_id=? ORDER BY created_at, rowid",
                              (cid,)).fetchall():
            t = dict(r)
            active = _active_proposals(conn, t["id"])
            confs = _confirmations(conn, t["id"])
            clock_by_role, _ = _clock(conn, t["id"])
            out.append({
                "id": t["id"], "title": t["title"], "status": t["status"], "mode": t["mode"],
                "created_at": t["created_at"], "updated_at": t["updated_at"],
                "pending_rerun": t["pending_rerun"], "rerun_reason": t["rerun_reason"],
                "proposal_count": len(active),
                "proposal_roles": sorted({p["role"] for p in active}),
                "confirmed_roles": sorted({c["role"] for c in confs if c["decision"] == "accept"}),
                "expected_roles": _required_roles(_composition_json(t), active),
                "has_candidate": bool(t.get("candidate_hash")),
                "candidate_hash": (t.get("candidate_hash") or "")[:12],
                "clock_minutes": clock_by_role,
                "q": _scope_json(t).get("q", {}),
                "scope": _scope_json(t),
            })
        return out
    finally:
        conn.close()


def topic_private(actor: dict[str, Any], tid: str) -> dict[str, Any]:
    """岗位私密底线/取舍顺序视图：只返回当前登录岗位本人的建议卡私密区。"""
    _require_topic_team(actor)
    conn = connect()
    try:
        topic = _load_topic(conn, tid)
        names = _names(conn)
        items = []
        for p in _active_proposals(conn, tid):
            if actor["role"] != p["role"]:
                continue
            try:
                private = json.loads(p["private_json"] or "{}")
            except json.JSONDecodeError:
                private = {}
            items.append({"proposal_id": p["id"], "role": p["role"],
                          "role_name": T.ROLE_NAMES.get(p["role"]), "author_name": names.get(p["author_id"]),
                          "private": {k: v for k, v in private.items() if v},
                          "visible_to": "proposer/owner/approver"})
        return {"topic_id": tid, "view": "private-bottoms",
                "scope": "仅当前岗位本人可见；经办、其它岗位、外部账号、导出与错误信息一律不返回",
                "items": items}
    finally:
        conn.close()


def reactivate_account(actor: dict[str, Any], account_id: str) -> dict[str, Any]:
    _audit(actor, "reactivate_account", "requested", {"target": account_id})
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            raise ApiError(404, "ACCOUNT_NOT_FOUND", account_id)
        if dict(row).get("active", 1) == 1:
            return {"account_id": account_id, "active": 1, "idempotent": True}
        conn.execute("UPDATE accounts SET active=1, offboarded_at=NULL, offboard_reason='' WHERE id=?",
                     (account_id,))
        conn.commit()
        return {"account_id": account_id, "active": 1, "reactivated": True}
    finally:
        conn.close()


def topic_role_clock(actor: dict[str, Any], tid: str, role: str, minutes: int,
                     note: str = "") -> dict[str, Any]:
    """可推进任务时间记账（分钟）：记录每岗实际/计划投入，不用于承诺完成时间。"""
    _require_topic_team(actor)
    if role not in (T.RESPONSIBLE_ROLES + (ROLE_OFFICER,)):
        raise ApiError(422, "VALIDATION", "未知岗位")
    if minutes < 0 or minutes > 240:
        raise ApiError(422, "VALIDATION", "单次记账分钟数需在 0..240")
    conn = connect()
    try:
        topic = _load_topic(conn, tid)
        _topic_mutable(topic)
        set_clock(conn, tid, role, minutes, note, actor["id"])
        conn.execute("UPDATE topics SET updated_at=? WHERE id=?", (now_iso(), tid))
        conn.commit()
    finally:
        conn.close()
    return topic_detail(actor, tid)
