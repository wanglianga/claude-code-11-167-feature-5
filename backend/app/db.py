"""SQLite 数据层：连接、schema、幂等种子。

所有协商事实（起草、内部备注、审核、批准、发包、收件、应用、回稿、接受、拒绝、
撤回、退出、定稿）均落库为只追加/可追溯记录；SQLite 文件即本题要求的事实存储。
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "platform.db"
DB_PATH = Path(os.environ.get("PLATFORM_DB", str(DEFAULT_DB_PATH)))

ROLE_OFFICER = "officer"        # 采购经办（我方起草、组稿议题、发送）
ROLE_LEGAL = "legal"            # 法务（内部风险/意见私域，议题责任岗之一）
ROLE_APPROVER = "approver"      # 业务负责人（批准后才能正式回稿，议题责任岗之一）
ROLE_FINANCE = "finance"        # 财务（付款/金额条款责任岗，议题责任岗之一）
ROLE_COUNTER = "counterparty"   # 对方模拟账号（本地收件模拟端）

# 可参与内部议题的三个岗位（业务负责人即 approver 账号）
INTERNAL_ROLES = {ROLE_OFFICER, ROLE_LEGAL, ROLE_APPROVER, ROLE_FINANCE}
TOPIC_RESPONSIBLE_ROLES = (ROLE_LEGAL, ROLE_FINANCE, ROLE_APPROVER)
SIDE_BY_ROLE = {
    ROLE_OFFICER: "A",
    ROLE_LEGAL: "A",
    ROLE_APPROVER: "A",
    ROLE_FINANCE: "A",
    ROLE_COUNTER: "B",
}

ACCOUNTS_SEED = [
    {
        "id": "acc_officer", "username": "officer", "password": "demo1234",
        "display_name": "王立业", "role": ROLE_OFFICER,
        "org": "华晟建设发展有限公司 · 采购部（采购经办）",
    },
    {
        "id": "acc_legal", "username": "legal", "password": "demo1234",
        "display_name": "李慎言", "role": ROLE_LEGAL,
        "org": "华晟建设发展有限公司 · 法务部（法务）",
    },
    {
        "id": "acc_approver", "username": "approver", "password": "demo1234",
        "display_name": "赵宏图", "role": ROLE_APPROVER,
        "org": "华晟建设发展有限公司 · 工程管理中心（业务负责人）",
    },
    {
        "id": "acc_finance", "username": "finance", "password": "demo1234",
        "display_name": "孙予安", "role": ROLE_FINANCE,
        "org": "华晟建设发展有限公司 · 财务中心（财务）",
    },
    {
        "id": "acc_counter", "username": "counterparty", "password": "demo1234",
        "display_name": "陈慕白", "role": ROLE_COUNTER,
        "org": "宏基建设集团有限公司（对方 · 本地模拟收件端）",
    },
]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  display_name TEXT NOT NULL,
  role TEXT NOT NULL,
  org TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  offboarded_at TEXT,
  offboard_reason TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
  id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  action TEXT NOT NULL,
  result TEXT NOT NULL,
  detail_json TEXT NOT NULL DEFAULT '{}',
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contracts (
  id TEXT PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  title TEXT NOT NULL,
  party_a TEXT NOT NULL,
  party_b TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'drafting',
  owner_id TEXT NOT NULL,
  base_snapshot_id TEXT,
  work_revision INTEGER NOT NULL DEFAULT 1,
  demo_tag TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  exited_by TEXT,
  exit_reason TEXT,
  exited_at TEXT
);
CREATE TABLE IF NOT EXISTS clauses (
  id TEXT NOT NULL,
  contract_id TEXT NOT NULL,
  position INTEGER NOT NULL,
  title TEXT NOT NULL,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (contract_id, id)
);
CREATE INDEX IF NOT EXISTS idx_clauses_contract ON clauses(contract_id, position);
CREATE TABLE IF NOT EXISTS variables (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  key TEXT NOT NULL,
  label TEXT NOT NULL,
  kind TEXT NOT NULL,
  value TEXT NOT NULL DEFAULT '',
  unit TEXT NOT NULL DEFAULT '',
  source_clause_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (contract_id, key)
);
CREATE TABLE IF NOT EXISTS legal_notes (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  clause_id TEXT,
  author_id TEXT NOT NULL,
  risk_level TEXT NOT NULL,
  category TEXT NOT NULL,
  content TEXT NOT NULL,
  suggestion TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_rounds (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  submitted_by TEXT NOT NULL,
  submitted_at TEXT NOT NULL,
  work_revision INTEGER NOT NULL,
  work_hash TEXT NOT NULL,
  legal_status TEXT NOT NULL DEFAULT 'pending',
  legal_by TEXT, legal_at TEXT, legal_comment TEXT DEFAULT '',
  decision TEXT NOT NULL DEFAULT 'pending',
  decision_by TEXT, decision_at TEXT, decision_comment TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS snapshots (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  side TEXT NOT NULL,
  author_id TEXT,
  kind TEXT NOT NULL,
  format TEXT,
  doc_json TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  package_id TEXT,
  parent_snapshot_id TEXT,
  round_no INTEGER NOT NULL DEFAULT 0,
  note TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE (contract_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_snapshots_contract ON snapshots(contract_id, seq);
CREATE TABLE IF NOT EXISTS packages (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  direction TEXT NOT NULL,
  sender_side TEXT NOT NULL,
  recipient_side TEXT NOT NULL,
  format TEXT NOT NULL,
  round_no INTEGER NOT NULL,
  spec_version TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  baseline_hash TEXT,
  result_hash TEXT,
  status TEXT NOT NULL DEFAULT 'sent',
  summary TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  applied_snapshot_id TEXT,
  apply_problems_json TEXT,
  applied_at TEXT,
  withdrawn_at TEXT,
  withdrawn_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_packages_contract ON packages(contract_id, created_at);
CREATE TABLE IF NOT EXISTS acceptances (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  side TEXT NOT NULL,
  account_id TEXT NOT NULL,
  snapshot_id TEXT NOT NULL,
  package_id TEXT,
  content_hash TEXT NOT NULL,
  round_no INTEGER,
  comment TEXT NOT NULL DEFAULT '',
  superseded INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rejections (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  side TEXT NOT NULL,
  account_id TEXT NOT NULL,
  snapshot_id TEXT,
  package_id TEXT,
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  kind TEXT NOT NULL,
  account_id TEXT,
  side TEXT,
  detail_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inbox_state (
  contract_id TEXT PRIMARY KEY,
  recipient_side TEXT NOT NULL DEFAULT 'B',
  current_snapshot_id TEXT,
  baseline_hash TEXT,
  cleared INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS final_contracts (
  id TEXT PRIMARY KEY,
  contract_id TEXT UNIQUE NOT NULL,
  content_hash TEXT NOT NULL,
  doc_json TEXT NOT NULL,
  a_acceptance_id TEXT NOT NULL,
  b_acceptance_id TEXT NOT NULL,
  finalized_by TEXT NOT NULL,
  finalized_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS topics (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL,
  title TEXT NOT NULL,
  scope_json TEXT NOT NULL DEFAULT '{}',
  mode TEXT NOT NULL DEFAULT 'independent',
  status TEXT NOT NULL DEFAULT 'open',
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  closed_at TEXT,
  closed_by TEXT,
  pending_rerun INTEGER NOT NULL DEFAULT 0,
  rerun_reason TEXT DEFAULT '',
  run_note TEXT DEFAULT '',
  run_suspends_clock INTEGER NOT NULL DEFAULT 1,
  previous_status TEXT,
  adopt_suggestion_id TEXT,
  candidate_text TEXT DEFAULT '',
  candidate_hash TEXT,
  composition_json TEXT NOT NULL DEFAULT '{}',
  candidate_snapshot_id TEXT,
  candidate_created_at TEXT,
  decisions_json TEXT NOT NULL DEFAULT '{}',
  open_breach INTEGER NOT NULL DEFAULT 0,
  deployed_at TEXT,
  deployed_by TEXT,
  deployed_clause_id TEXT,
  recheck_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_topics_contract ON topics(contract_id, created_at);
CREATE TABLE IF NOT EXISTS topic_proposals (
  id TEXT PRIMARY KEY,
  topic_id TEXT NOT NULL,
  role TEXT NOT NULL,
  author_id TEXT NOT NULL,
  card_json TEXT NOT NULL,
  private_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'submitted',
  created_at TEXT NOT NULL,
  withdrawn_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_topic_proposals_topic ON topic_proposals(topic_id, created_at);
CREATE TABLE IF NOT EXISTS topic_confirmations (
  id TEXT PRIMARY KEY,
  topic_id TEXT NOT NULL,
  role TEXT NOT NULL,
  account_id TEXT NOT NULL,
  candidate_hash TEXT NOT NULL,
  scope_json TEXT NOT NULL,
  decision TEXT NOT NULL,
  comment TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_topic_confirmations_topic ON topic_confirmations(topic_id, created_at);
CREATE TABLE IF NOT EXISTS topic_clock_events (
  id TEXT PRIMARY KEY,
  topic_id TEXT NOT NULL,
  role TEXT NOT NULL,
  kind TEXT NOT NULL,
  minutes INTEGER NOT NULL,
  note TEXT DEFAULT '',
  created_by TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_topic_clock_topic ON topic_clock_events(topic_id, created_at);
"""


def init_db(seed_story: bool = True) -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        # 轻量迁移：老库的 accounts 表补齐岗位可用性与离职字段
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)").fetchall()}
        for col, ddl in (
            ("active", "ALTER TABLE accounts ADD COLUMN active INTEGER NOT NULL DEFAULT 1"),
            ("offboarded_at", "ALTER TABLE accounts ADD COLUMN offboarded_at TEXT"),
            ("offboard_reason", "ALTER TABLE accounts ADD COLUMN offboard_reason TEXT DEFAULT ''"),
        ):
            if col not in cols:
                conn.execute(ddl)
        ts = now_iso()
        for a in ACCOUNTS_SEED:
            conn.execute(
                "INSERT OR IGNORE INTO accounts(id,username,password,display_name,role,org,created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (a["id"], a["username"], a["password"], a["display_name"], a["role"], a["org"], ts),
            )
        if seed_story and conn.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 0:
            from . import services  # 延迟导入避免循环
            services.seed_story_contract(conn)
        conn.commit()
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def fetch_account(conn: sqlite3.Connection, account_id: str | None) -> dict[str, Any] | None:
    if not account_id:
        return None
    return row_to_dict(conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone())


def next_fact_seq(conn: sqlite3.Connection, contract_id: str) -> int:
    row = conn.execute("SELECT COALESCE(MAX(seq),0)+1 AS s FROM facts WHERE contract_id=?",
                       (contract_id,)).fetchone()
    return int(row["s"])


def add_fact(conn: sqlite3.Connection, contract_id: str, kind: str, *,
             account_id: str | None = None, side: str | None = None,
             detail: dict[str, Any] | None = None, created_at: str | None = None) -> dict[str, Any]:
    import json
    fid = new_id("fact")
    seq = next_fact_seq(conn, contract_id)
    ts = created_at or now_iso()
    conn.execute(
        "INSERT INTO facts(id,contract_id,seq,kind,account_id,side,detail_json,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (fid, contract_id, seq, kind, account_id, side,
         json.dumps(detail or {}, ensure_ascii=False), ts),
    )
    return {"id": fid, "seq": seq, "kind": kind, "created_at": ts, "detail": detail or {}}
