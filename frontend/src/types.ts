// 前端与后端共享的松散类型（后端返回以 JSON 为准，这里只约束常用字段）

export type Role = 'officer' | 'legal' | 'finance' | 'approver' | 'counterparty'

export interface Account {
  id: string
  username: string
  password?: string
  display_name: string
  role: Role
  org: string
}

export interface ContractSummary {
  id: string
  code: string
  title: string
  party_a: string
  party_b: string
  status: 'drafting' | 'negotiating' | 'ready_to_finalize' | 'finalized' | 'terminated' | string
  demo_tag: string | null
  work_revision: number
  created_at: string
  updated_at: string
  package_count: number
  unread_count: number
  readiness_ready: boolean
  current_hash: string
}

export interface ClauseRow {
  id: string
  contract_id: string
  position: number
  title: string
  text: string
  created_at: string
  updated_at: string
}

export interface VariableRow {
  id: string
  contract_id: string
  key: string
  label: string
  kind: 'amount' | 'term' | 'date' | 'ratio' | 'text' | string
  value: string
  unit: string
  source_clause_id: string | null
}

export interface LegalNote {
  id: string
  contract_id: string
  clause_id: string | null
  author_id: string
  author_name?: string
  risk_level: 'high' | 'medium' | 'low' | string
  category: string
  content: string
  suggestion: string
  status: 'open' | 'addressed' | 'rejected' | string
  created_at: string
  updated_at: string
}

export interface ReviewRound {
  id: string
  contract_id: string
  seq: number
  submitted_by: string
  submitted_by_name?: string
  submitted_at: string
  work_revision: number
  work_hash: string
  legal_status: 'pending' | 'cleared' | 'flagged' | string
  legal_by?: string | null
  legal_by_name?: string
  legal_at?: string | null
  legal_comment?: string
  decision: 'pending' | 'approved' | 'changes_requested' | string
  decision_by?: string | null
  decision_by_name?: string
  decision_at?: string | null
  decision_comment?: string
}

export interface AcceptanceInfo {
  id: string
  contract_id: string
  side: 'A' | 'B'
  account_id: string
  account_name?: string
  snapshot_id: string
  package_id: string | null
  content_hash: string
  round_no: number | null
  comment: string
  superseded: number
  created_at: string
}

export interface Readiness {
  ready: boolean
  hash: string | null
  latest_snapshot_id: string | null
  latest_seq?: number
  a: AcceptanceInfo | null
  b: AcceptanceInfo | null
}

export interface PackageBrief {
  id: string
  contract_id: string
  direction: 'outbound' | 'inbound'
  sender_side: 'A' | 'B'
  recipient_side: 'A' | 'B'
  format: 'full' | 'delta' | string
  round_no: number
  status: string
  summary: string
  created_at: string
  payload_hash?: string | null
  baseline_hash?: string | null
  result_hash?: string | null
  applied_snapshot_id?: string | null
  applied_at?: string | null
  withdrawn_at?: string | null
  payload_stats: {
    clause_count?: number
    clause_text_chars?: number
    op_count?: number
    ops_text_chars?: number
    payload_chars?: number
  }
  note?: string
}

export interface VersionSide {
  snapshot_id: string
  seq: number
  side: string
  kind: string
  hash: string
  created_at: string
  package_id: string | null
  rendered: RenderedClause[]
}

export interface Fact {
  id: string
  seq: number
  kind: string
  account_id: string | null
  account_name?: string
  side?: string | null
  detail: Record<string, any>
  created_at: string
}

export interface ContractDetailInternal {
  view: 'internal'
  contract: ContractSummary & {
    owner_id: string
    base_snapshot_id: string | null
    exited_by?: string | null
    exit_reason?: string | null
    exited_at?: string | null
  }
  clauses: ClauseRow[]
  variables: VariableRow[]
  notes: LegalNote[]
  review_rounds: ReviewRound[]
  readiness: Readiness
  timeline: Fact[]
  inbox: {
    contract_id: string
    recipient_side: string
    current_snapshot_id: string | null
    baseline_hash: string | null
    cleared: number
    updated_at: string
  } | null
  supplement_requested: boolean
  final: { id: string; content_hash: string; finalized_at: string; a_acceptance_id: string; b_acceptance_id: string } | null
  inbound_packages: PackageBrief[]
  outbound_packages?: PackageBrief[]
}

export interface ContractDetailExternal {
  view: 'counterparty'
  contract: Pick<ContractSummary, 'id' | 'code' | 'title' | 'party_a' | 'party_b' | 'status' | 'created_at' | 'updated_at'>
  readiness: Readiness
  inbox: {
    contract_id: string
    recipient_side: string
    current_snapshot_id: string | null
    baseline_hash: string | null
    cleared: number
    updated_at: string
  }
  packages: PackageBrief[]
  timeline: Fact[]
  external_notice: string
}

export type ContractDetail = ContractDetailInternal | ContractDetailExternal

export interface Problem {
  code: string
  severity: 'error' | 'warning'
  message: string
  clause_id?: string | null
  target_id?: string
  variable_key?: string
  [k: string]: any
}

export interface DiffSegment {
  op: 'equal' | 'add' | 'del'
  text: string
}

export interface ClauseDiff {
  id: string
  old_no: number
  new_no: number
  old_title: string
  new_title: string
  field_changes: string[]
  text_diff: DiffSegment[] | null
  title_diff: DiffSegment[] | null
}

export interface AffectedRef {
  source_id: string
  source_title: string
  target_id: string
  target_title: string
  reasons: string[]
  old_label: string | null
  new_label: string | null
  label_changed: boolean
}

export interface VariableChange {
  key: string
  change: 'added' | 'deleted' | 'modified'
  changes?: Record<string, { old: string; new: string }>
  old?: any
  new?: any
  usage_locations?: { clause_id: string; clause_title: string }[]
}

export interface DiffReport {
  added: { id: string; no: number; title: string; text: string }[]
  deleted: { id: string; no: number; title: string; text: string }[]
  modified: ClauseDiff[]
  order_changes: { id: string; title: string; old_no: number; new_no: number }[]
  variable_changes: VariableChange[]
  affected_refs: AffectedRef[]
  edges: { source_id: string; target_id: string }[]
  problems: Problem[]
  summary: {
    added: number
    deleted: number
    modified: number
    reordered: number
    variables_changed: number
    affected_refs: number
    errors: number
  }
  base_snapshot_id?: string | null
  base_hash?: string
  current_hash?: string
  left?: VersionSide
  right?: VersionSide
}

export interface RenderedClause {
  id: string
  no: number
  title: string
  raw_text: string
  text: string
  refs: string[]
  vars: string[]
}

export interface SnapshotDetail {
  snapshot: {
    id: string
    contract_id: string
    seq: number
    side: 'A' | 'B'
    author_id: string | null
    author_name?: string
    kind: string
    format: string | null
    content_hash: string
    package_id: string | null
    parent_snapshot_id: string | null
    round_no: number
    note: string
    created_at: string
  }
  doc: ContractDoc
  rendered: RenderedClause[]
  verification: { hash_match: boolean; problems: Problem[] }
}

export interface ContractDoc {
  spec?: string
  title: string
  party_a: string
  party_b: string
  variables: DocVariable[]
  clauses: { id: string; title: string; text: string }[]
}

export interface DocVariable {
  key: string
  label: string
  kind: string
  value: string
  unit: string
  source_clause_id?: string | null
}

export interface PackageDetail {
  package: PackageBrief
  payload: any
  verification: { ok: boolean; format: string; problems: Problem[]; reconstructed_hash?: string; expected_hash?: string }
}

export interface VerifyReport {
  ok: boolean
  started_at: string
  finished_at: string
  total_checks: number
  passed_checks: number
  metrics: any
  scenarios: ScenarioEntry[]
}

export interface ScenarioCheck {
  name: string
  ok: boolean
  detail: any
}

export interface ScenarioEntry {
  key: string
  title: string
  ok: boolean
  checks: ScenarioCheck[]
  error?: { type: string; message: string; trace?: string } | null
  result?: any
}

export interface TopicCard {
  kind: 'text' | 'mutex' | 'concern' | string
  clause_id?: string | null
  title: string
  primary: string
  alternatives: string[]
  reason: string
  premises: string[]
  trigger?: string
  amount?: string
  original_text?: string
  role?: string
}

export interface TopicPrivate {
  bottom_line?: string
  tradeoff?: string
  private_reason?: string
}

export interface TopicProposal {
  id: string
  role: string
  role_name: string
  author_id: string
  author_name: string
  status: 'submitted' | 'withdrawn' | 'adopted' | 'not_chosen' | string
  created_at: string
  withdrawn_at?: string | null
  card: TopicCard
  private_visible: boolean
  private?: TopicPrivate
  decided?: { reason?: string } | null
}

export interface TopicAnalysis {
  per_role: Record<string, any[]>
  clause_conflicts: any[]
  amount_conflicts: any[]
  premise_conflicts: any[]
  active_alternatives: Record<string, string[]>
  amount_floor: Record<string, number | null>
  trigger_claims: Record<string, string[]>
  amount_claims: Record<string, string[]>
  configurable: boolean
  rendered_titles: Record<string, string>
  reference_impact?: { index: number; role: string; source_id: string; target_id: string; target_title: string; label: string; reason: string }[]
  variable_impact?: { variable: string; usages: { clause_id: string; clause_title: string }[] }[]
}

export interface TopicConfirmation {
  id: string
  role: string
  role_name: string
  account_id: string
  account_name: string
  candidate_hash: string
  scope: {
    topic_id?: string
    candidate_hash?: string
    text?: string
    clause_id?: string | null
    reference_clause?: string | null
    premises?: string[]
    origin?: string
    note?: string
  }
  decision: 'accept' | 'reject' | string
  comment: string
  created_at: string
}

export interface TopicRoleStatus {
  role: string
  role_name: string
  submitted: number
  proposal_roles: string[]
  confirmed: boolean
  is_required?: boolean
  clock_minutes: number
  waiting: string | null
}

export interface TopicCandidate {
  text: string
  hash: string
  created_at?: string
  origin: 'adopt' | 'custom' | string
  scope: Record<string, any>
  included: (number | null)[]
  premises: string[]
  origin_note: string
}

export interface TopicDetail {
  view: 'topic'
  topic: {
    id: string
    contract_id: string
    title: string
    mode: string
    status: string
    created_at: string
    updated_at: string
    closed_at?: string | null
    closed_by?: string | null
    pending_rerun: number
    rerun_reason: string
    run_note: string
    scope?: {
      clause_id?: string | null
      reference_clause?: string | null
      variable_keys?: string[]
      q?: Record<string, any>
    }
    deployed_at?: string | null
    deployed_by?: string | null
    deployed_clause_id?: string | null
  }
  contract_id: string
  proposals: TopicProposal[]
  analysis: TopicAnalysis
  confirmations: TopicConfirmation[]
  candidate: TopicCandidate | null
  composition: any
  decision: { adopted_id: string | null; conflicts: any[] }
  role_status: TopicRoleStatus[]
  clock: { by_role: Record<string, number>; events: any[] }
  rerun: { pending: number; reason: string }
  my_role: string
  my_can_act: boolean
  my_required: boolean
  can_assemble: boolean
  recheck_list: any[]
}

export interface TopicSummary {
  id: string
  title: string
  status: string
  mode: string
  pending_rerun: number
  rerun_reason: string
  proposal_count: number
  proposal_roles: string[]
  confirmed_roles: string[]
  expected_roles: string[]
  has_candidate: boolean
  candidate_hash: string
  clock_minutes: Record<string, number>
  q: Record<string, any>
  scope: Record<string, any>
  created_at: string
  updated_at: string
}

export interface TopicExport {
  export: string
  topic: any
  proposals: { role: string; role_name: string; title: string; kind: string; clause_id?: string | null; primary: string; alternatives: string[]; reason: string; premises: string[]; trigger?: string; amount?: string; status: string }[]
  candidate: { text: string; hash: string; premises: string[]; origin: string } | null
  privacy_notice: string
  attachments?: any[]
  no_private_attachments?: boolean
}

export interface TopicPreview {
  topic_id: string
  contract: { id: string; status: string; work_revision: number }
  outbound_text: string | null
  outbound_raw: string | null
  outbound_clause_id: string | null
  topic_candidate: TopicCandidate | null
  candidate_in_draft: boolean
  topic_status: string
  topic_all_roles_confirmed: boolean
  approval: { present: boolean; review_id: string | null; work_revision: number }
  blocked_by_approval: boolean
  internal_unfinished: boolean
  external_reply_pending: boolean
  external_replys: { package_id: string; format: string; created_at: string }[]
  other_topics: any[]
  warnings: string[]
  privacy_notice: string
}
