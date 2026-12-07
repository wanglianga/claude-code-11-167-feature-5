import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { toast } from '../components/Toast'
import { Badge, Button, ErrorBox, Field, Modal, Spinner, Tabs } from '../components/ui'
import { cn, fmtTime } from '../protocol'
import type { Account, ContractDetailInternal, ContractDoc, Problem, TopicCard, TopicDetail, TopicExport, TopicPreview, TopicProposal, TopicSummary } from '../types'

const STATUS_LABEL: Record<string, string> = {
  open: '待办理', needs_rerun: '待重核（依据已变化）', assembling: '组稿中',
  pending_confirm: '待相关岗确认', confirmed: '相关岗已确认·待落稿',
  deployed: '已写入工作稿', closed: '已归档', terminated: '已取消',
}
const ROLE_NAMES: Record<string, string> = {
  legal: '法务', finance: '财务', approver: '业务负责人', officer: '采购经办', counterparty: '对方',
}
const ROLE_TONE: Record<string, any> = { legal: 'purple', finance: 'cyan', approver: 'green', officer: 'blue', counterparty: 'amber' }

function roleLabel(r: string) { return ROLE_NAMES[r] || r }
function roleTone(r: string): any { return ROLE_TONE[r] || 'gray' }
function statusTone(s: string): any {
  if (s === 'deployed' || s === 'confirmed' || s === 'closed') return 'green'
  if (s === 'needs_rerun' || s === 'pending_confirm' || s === 'assembling') return 'amber'
  if (s === 'terminated') return 'red'
  return 'blue'
}

function Marked({ text, doc }: { text: string; doc: ContractDoc | null }) {
  if (!doc) return <>{text}</>
  const rendered = (() => {
    try {
      const varMap = new Map(doc.variables.map((v) => [v.key, v]))
      const noMap = new Map(doc.clauses.map((c, i) => [c.id, i + 1]))
      const titleMap = new Map(doc.clauses.map((c) => [c.id, c.title]))
      return (text || '')
        .replace(/⟦v:([A-Za-z0-9_.\-]+)⟧/g, (m, k: string) => {
          const v = varMap.get(k); return v ? `${v.value}${v.unit || ''}` : m
        })
        .replace(/⟦r:([A-Za-z0-9_.\-]+)⟧/g, (m, k: string) =>
          noMap.has(k) ? `第${noMap.get(k)}条《${titleMap.get(k) || ''}》` : m)
    } catch { return text }
  })()
  return <span className="topic-marked">
    {rendered.split(/(第\d+条《[^》]*》)/).map((seg, i) =>
      /第\d+条《/.test(seg) && i % 2 === 1
        ? <span key={i} className="tok-ref">{seg}</span>
        : <span key={i}>{seg}</span>)}
  </span>
}

export default function TopicsPage() {
  const { cid = '' } = useParams()
  const nav = useNavigate()
  const { account } = useAuth()
  const [contract, setContract] = useState<ContractDetailInternal | null>(null)
  const [topics, setTopics] = useState<TopicSummary[] | null>(null)
  const [selected, setSelected] = useState<TopicDetail | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const loadList = useCallback(async () => {
    try {
      const [c, t] = await Promise.all([api.getContract(cid), api.listTopics(cid)])
      setContract(c as ContractDetailInternal); setTopics(t.topics); setErr(null)
    } catch (e: any) { setErr(e.message) }
  }, [cid])

  useEffect(() => { void loadList() }, [loadList])

  const loadTopic = useCallback(async (tid: string) => {
    try { setSelected(await api.topicDetail(tid)); setErr(null) } catch (e: any) { setErr(e.message) }
  }, [])

  useEffect(() => {
    if (!topics?.length) return
    if (!selected || !topics.some((t) => t.id === selected.topic.id)) void loadTopic(topics[0].id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [topics])

  async function refreshAll() {
    await loadList()
    if (selected) await loadTopic(selected.topic.id)
  }

  async function run(key: string, fn: () => Promise<any>, okMsg: string) {
    setBusy(key)
    try { await fn(); toast(okMsg, 'success', 6000); await refreshAll() }
    catch (e: any) { toast(e.message, 'error', 9000) }
    finally { setBusy(null) }
  }

  if (err && !topics) return <div className="main"><ErrorBox error={{ message: err }} onRetry={loadList} /></div>
  if (!contract || !topics) return <div className="main"><Spinner label="加载跨岗位议题…" /></div>

  return (
    <div className="main" style={{ maxWidth: 1720 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">跨岗位议题办理 · 独立建议模式</h1>
          <div className="page-subtitle">
            经办围绕确切条款/变量/引用发起内部议题；法务、财务、业务负责人各写主张、理由及<b>仅本岗位可见</b>的让步底线；
            可共享文字与岗位私密理由分表存储。经办明确选用或调和成完整候选，相关岗在同一份最终文字+前提上确认。
            当前身份：<b>{account?.display_name}（{roleLabel(account?.role || '')}）</b>。
          </div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/edit`)}>条款编辑/差异</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/review`)}>内部审核</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/final`)}>定稿预览</Button>
        </div>
      </div>

      {topics.length === 0 ? (
        <div className="card card-pad">
          <div className="empty"><div className="empty-text">本合同尚未开启跨岗位议题</div>
            <div className="empty-hint">点击左栏「＋ 发起议题」，由采购经办针对确切条款/变量/引用发起；或在工作台用「协商合同」模板创建带预置付款议题的合同。</div>
          </div>
        </div>
      ) : null}

      {selected && (
        <div className="topic-layout">
          <aside className="topic-col">
            <div className="card card-pad">
              <div className="card-title between"><span>议题（{topics.length}）</span><Badge tone="gray">独立建议</Badge></div>
              <div className="clause-list">
                {topics.map((t) => (
                  <div key={t.id} className={cn('clause-item', selected?.topic.id === t.id && 'active')} onClick={() => loadTopic(t.id)}>
                    <div className="ci-row1"><span className="ci-title">{t.title}</span></div>
                    <div className="ci-id">{t.id}</div>
                    <div className="ci-badges">
                      <Badge tone={statusTone(t.status)}>{STATUS_LABEL[t.status] || t.status}</Badge>
                      {t.pending_rerun === 1 && <Badge tone="red">待重核</Badge>}
                      <Badge tone="gray">{t.proposal_count} 条责任岗建议</Badge>
                    </div>
                    {(t.expected_roles || []).length > 0 && (
                      <div className="ci-badges">
                        {t.expected_roles.map((r) => (
                          <Badge key={r} tone={t.confirmed_roles.includes(r) ? 'green' : 'gray'}>
                            {roleLabel(r)}{t.confirmed_roles.includes(r) ? ' ✓' : ''}
                          </Badge>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
            <div className="card card-pad mt-12">
              <div className="card-title">为什么只做独立建议</div>
              <p className="muted" style={{ fontSize: 12.5, lineHeight: 1.8, margin: 0 }}>
                样例：法务与财务各需 10 分钟写初稿。共同稿方式为法务先 10 分钟、财务在其稿上审改 10 分钟，共 20 分钟，
                且改字会让另一岗正在审的依据变化、需要重看并等待。
                独立方式为两岗同时 10 分钟完成，经办对不同付款触发再用 5 分钟形成唯一候选，共 15 分钟，但多一次组合检查。
                时间是<b>可推进任务</b>：若实际争议未解，则继续待协商，不承诺一定 15 分钟搞定。
              </p>
            </div>
          </aside>
          <section className="topic-main">
            <TopicWorkarea d={selected} account={account!} cid={cid} doc={docOf(contract)} busy={busy}
              run={run} reload={() => loadTopic(selected.topic.id)} onListChange={loadList} />
          </section>
        </div>
      )}
    </div>
  )
}

function docOf(c: ContractDetailInternal): ContractDoc {
  return {
    title: c.contract.title, party_a: c.contract.party_a, party_b: c.contract.party_b,
    clauses: c.clauses.map((x) => ({ id: x.id, title: x.title, text: x.text })),
    variables: c.variables.map((v) => ({ key: v.key, label: v.label, kind: v.kind, value: v.value, unit: v.unit, source_clause_id: v.source_clause_id })),
  }
}

/* ============================= 组合冲突分析 ============================= */
function AnalysisTab({ d, doc }: { d: TopicDetail; doc: ContractDoc }) {
  const a = d.analysis
  return (
    <div>
      <div className="private-banner">组合检查：各岗位独立通过不能自动相加。下列冲突须由经办明确取舍或调和；前提不能共存时不得落稿。</div>
      <div className="grid grid-3" style={{ gap: 10, marginBottom: 12 }}>
        <StatCard label="条款文字冲突" n={a.clause_conflicts.length} tone={a.clause_conflicts.length ? 'red' : 'green'} />
        <StatCard label="触发/金额冲突" n={a.amount_conflicts.length} tone={a.amount_conflicts.length ? 'amber' : 'green'} />
        <StatCard label="前提不能共存" n={a.premise_conflicts.length} tone={a.premise_conflicts.length ? 'red' : 'green'} />
      </div>
      {a.clause_conflicts.map((c: any, i) => (
        <div key={i} className="problem-panel" style={{ marginBottom: 8 }}>
          <div className="problem-panel-title">条款冲突 · {c.clause_id || '—'}</div>
          <div style={{ fontSize: 13 }}>{c.message}</div>
          {(c.proposals || []).map((p: any, k: number) => (
            <div key={k} className="topic-alt"><Badge tone={roleTone(p.role)}>{roleLabel(p.role)}</Badge>{p.title}</div>
          ))}
        </div>
      ))}
      {a.amount_conflicts.map((c: any, i) => (
        <div key={i} className="problem-panel" style={{ marginBottom: 8 }}>
          <div className="problem-panel-title">{c.type === 'same_trigger' ? '同一触发多个处理' : '同一金额多个口径'}</div>
          <div style={{ fontSize: 13 }}>{c.message}</div>
        </div>
      ))}
      {a.premise_conflicts.map((c: any, i) => (
        <div key={i} className="problem-panel" style={{ marginBottom: 8 }}>
          <div className="problem-panel-title">前提不共存 · 变量 {c.variable}</div>
          <div style={{ fontSize: 13 }}>{c.message}</div>
          <div className="flex gap-6 wrap mt-8">
            {Object.entries(c.values || {}).map(([v, roles]: any) => (
              <Badge key={v} tone="amber">{c.variable + '=' + v + '（' + (Array.isArray(roles) ? roles.join('、') : roles) + '）'}</Badge>
            ))}
          </div>
        </div>
      ))}
      {a.clause_conflicts.length + a.amount_conflicts.length + a.premise_conflicts.length === 0 && (
        <div className="muted" style={{ fontSize: 13 }}>当前共享建议之间未检测到条款文字/触发金额/前提冲突（仍需经办实际组稿时再做一次组合检查）。</div>
      )}
      {(a.reference_impact?.length || 0) > 0 && (
        <div className="mt-12">
          <div className="card-title" style={{ fontSize: 13.5 }}>两个相冲条件的影响引用（取舍会牵动哪些条款）</div>
          {a.reference_impact!.map((r, i) => (
            <div key={i} className="topic-alt">
              <Badge tone={roleTone(r.role)}>{roleLabel(r.role)}</Badge>{' '}
              <code className="mono">{r.source_id}</code> 依据 <code className="mono">{r.target_id}</code>
              {' '}<Marked text={r.label || ''} doc={doc} /> <span className="muted">— {r.reason}</span>
            </div>
          ))}
        </div>
      )}
      {(a.variable_impact?.length || 0) > 0 && (
        <div className="mt-12">
          <div className="card-title" style={{ fontSize: 13.5 }}>变量使用位置（前提变化会影响哪些条款）</div>
          {a.variable_impact!.map((v, i) => (
            <div key={i} className="topic-alt"><code className="mono">{v.variable}</code>{' '}
              {v.usages.map((u, k) => <Badge key={k} tone="cyan">{u.clause_title || u.clause_id}</Badge>)}</div>
          ))}
        </div>
      )}
      <div className="mt-12">
        <div className="card-title" style={{ fontSize: 13.5 }}>各岗位独立主张（互斥、不混算）</div>
        {(Object.keys(a.per_role) as string[]).filter((r) => (a.per_role[r] || []).length).map((r) => (
          <div key={r} style={{ marginBottom: 8 }}>
            <Badge tone={roleTone(r)}>{roleLabel(r)}</Badge>
            {(a.per_role[r] || []).map((x: any, i: number) => (
              <span key={i} className="topic-role-claim">#{x.index} {x.title}{x.occurs_in_current === false ? '（原文已不在工作稿）' : ''}</span>
            ))}
          </div>
        ))}
      </div>
    </div>
  )
}
function StatCard({ label, n, tone }: { label: string; n: number; tone: any }) {
  const color = n > 0 && tone === 'red' ? 'var(--red)' : n > 0 && tone === 'amber' ? 'var(--amber)' : 'var(--green)'
  return (
    <div className="card card-pad" style={{ boxShadow: 'none' }}>
      <div className="stat-num" style={{ fontSize: 22, color }}>{n}</div>
      <div className="stat-label">{label}</div>
    </div>
  )
}

/* ============================= 组稿 / 唯一候选 ============================= */
function CandidateTab({ d, doc, adopted, busy, run, canAssemble, onAssemble }: {
  d: TopicDetail; doc: ContractDoc; adopted: TopicProposal | null
  busy: string | null; run: (k: string, fn: () => Promise<any>, ok: string) => Promise<void>
  canAssemble: boolean; onAssemble: () => void
}) {
  const comp = d.composition || {}
  const includes = comp.includes || []
  const altDec = comp.alternative_decisions || {}
  const reasons = comp.proposal_reasons || {}
  return (
    <div>
      <div className="private-banner">经办不能以最后保存者胜出：必须呈现两个相冲条件及影响引用，明确选用或获准的新折中，并让相关岗确认同一份文字；未采建议保留原因。</div>
      <div className="flex gap-8 wrap" style={{ marginBottom: 10 }}>
        <Button onClick={onAssemble} disabled={!canAssemble || busy === 'assemble'}>组稿 / 选用唯一候选</Button>
        {canAssemble && <span className="muted" style={{ fontSize: 12 }}>组稿时会强制检查前提共存与是否改写他人依据；冲突则不形成候选。</span>}
      </div>
      {adopted && <div className="topic-reason">当前选用自：<Badge tone={roleTone(adopted.role)}>{adopted.role_name}</Badge>{adopted.card.title}</div>}
      {includes.length > 0 && (
        <div className="mt-8">
          <div className="card-title" style={{ fontSize: 13.5 }}>组稿包含</div>
          {includes.map((x: any, i: number) => (
            <div key={i} className="topic-alt">#{x.proposal_index} <Badge tone={roleTone(x.role)}>{roleLabel(x.role)}</Badge>{' '}{x.title}</div>
          ))}
        </div>
      )}
      {Object.keys(altDec).length > 0 && (
        <div className="mt-12">
          <div className="card-title" style={{ fontSize: 13.5 }}>互斥备选的明确决策（不能只在建议卡上打勾）</div>
          {Object.entries(altDec).map(([alt, x]: any) => (
            <div key={alt} className="topic-alt"><Badge tone={x.decision === 'chosen' ? 'green' : 'gray'}>{x.decision === 'chosen' ? '采纳' : '否决'}</Badge>
              <Marked text={alt} doc={doc} /> <span className="muted">— {x.reason}</span></div>
          ))}
        </div>
      )}
      {Object.keys(reasons).length > 0 && (
        <div className="mt-12">
          <div className="card-title" style={{ fontSize: 13.5 }}>未采建议及保留原因</div>
          {d.proposals.filter((p) => reasons[p.id]).map((p) => (
            <div key={p.id} className="note-suggest"><b>{p.card.title}</b>（{p.role_name}）：{reasons[p.id]}</div>
          ))}
        </div>
      )}
      {!d.candidate && !adopted && <div className="muted mt-12">尚未组稿。先用「组稿 / 选用唯一候选」明确一条文字。</div>}
      {d.candidate?.origin === 'custom' && (
        <div className="problem-panel mt-12" style={{ borderColor: '#f0d9b5', background: 'var(--amber-soft)' }}>
          <div className="problem-panel-title" style={{ color: 'var(--amber)' }}>这是经办调和的新折中，不是任一岗位独立通过</div>
          <div style={{ fontSize: 13 }}>组合已通过额外前提共存检查；仍需相关岗对同一份最终文字确认（不能把独立通过相加成最终批准）。</div>
        </div>
      )}
    </div>
  )
}

/* ============================= 相关岗确认 ============================= */
function ConfirmTab({ d, account, doc, myConf, required, allConfirmed, busy, run, closed, done, pendingRerun }: {
  d: TopicDetail; account: Account; doc: ContractDoc
  myConf: any; required: any[]; allConfirmed: boolean; busy: string | null
  run: (k: string, fn: () => Promise<any>, ok: string) => Promise<void>
  closed: boolean; done: boolean; pendingRerun: boolean
}) {
  const [comment, setComment] = useState('')
  const [reject, setReject] = useState(false)
  const canAct = d.my_required && !closed && !pendingRerun && d.candidate
  return (
    <div>
      <div className="private-banner">确认范围只指最终被采用的文字与必要前提，不是在各自建议卡上打勾；一份确认只对同一候选哈希有效，候选一变旧确认全部失效。</div>
      {!d.candidate && <div className="muted">尚未形成候选，无法确认。</div>}
      {d.candidate && (
        <>
          <div className="topic-candidate-text"><Marked text={d.candidate.text} doc={doc} /></div>
          <div className="flex gap-6 wrap mt-8">
            <Badge tone="blue">候选 {d.candidate.hash.slice(0, 12)}…</Badge>
            {d.candidate.premises.map((p, i) => <Badge key={i} tone="gray">前提 {p}</Badge>)}
            <Badge tone="gray">锚定条款 {d.candidate.scope?.clause_id || '—'}</Badge>
            <Badge tone="gray">引用 {d.candidate.scope?.reference_clause || '—'}</Badge>
          </div>
          <div className="mt-12">
            <div className="card-title" style={{ fontSize: 13.5 }}>相关岗确认状态（必须指同一最终文字）</div>
            {required.map((r) => {
              const c = d.confirmations.find((x) => x.role === r.role && x.candidate_hash === d.candidate!.hash)
              return (
                <div key={r.role} className="topic-confirm-row">
                  <Badge tone={roleTone(r.role)}>{r.role_name}</Badge>
                  <span className="muted">{r.clock_minutes} 分钟</span>
                  {c ? <Badge tone={c.decision === 'accept' ? 'green' : 'red'}>{c.decision === 'accept' ? '已确认同一文字' : '已拒绝'}</Badge>
                    : <Badge tone="amber">未确认</Badge>}{' '}
                  {r.waiting && <span className="muted" style={{ fontSize: 12 }}>等待：{r.waiting}</span>}
                  {c?.comment && <span className="muted" style={{ fontSize: 12 }}>附言：{c.comment}</span>}
                </div>
              )
            })}
            <div className="muted" style={{ fontSize: 12.5, marginTop: 6 }}>
              本议题所有提交过建议的岗位都必须确认同一份最终文字；未参与本议题的岗位不会被拉进来，也不能代替相关岗扩大确认范围。
            </div>
          </div>
          {(myConf && myConf.decision === 'accept') ? (
            <div className="readiness-banner readiness-ready mt-12"><div className="readiness-icon">✓</div>
              <div><b>你已在本议题最终文字上确认</b><div className="muted" style={{ fontSize: 12.5 }}>确认范围：{myConf.scope?.text?.slice(0, 60)}…；前提 {(myConf.scope?.premises || []).join('；') || '无'}。该确认不等于全约接受，也不等于主任务批准。</div></div>
            </div>
          ) : canAct ? (
            <div className="card card-pad mt-12" style={{ boxShadow: 'none', background: '#fbfcfe' }}>
              <div className="card-title" style={{ fontSize: 13.5 }}>以「{roleLabel(account.role)}」确认这份最终文字</div>
              <Field label="附言（可选）"><input value={comment} onChange={(e) => setComment(e.target.value)} /></Field>
              <label className="checkbox-row"><input type="checkbox" checked={reject} onChange={(e) => setReject(e.target.checked)} />
                我不是确认，而是拒绝这份最终文字（会记录并要求经办重新组稿）</label>
              <div className="flex gap-8 mt-8">
                <Button variant={reject ? 'danger' : 'success'} disabled={busy === 'confirm'}
                  onClick={() => run('confirm', () => api.confirmTopic(d.topic.id, { decision: reject ? 'reject' : 'accept', comment }), reject ? '已记录拒绝' : '已确认同一最终文字与前提')}>
                  {busy === 'confirm' ? '提交中…' : reject ? '拒绝该最终文字' : '✅ 确认该最终文字'}
                </Button>
              </div>
            </div>
          ) : d.my_can_act ? (
            <div className="muted mt-12">你的岗位与本议题相关，但当前不是这份最终文字的相关岗，或议题尚未形成候选/待重核，暂不能确认。</div>
          ) : (
            <div className="muted mt-12">当前身份（{roleLabel(account.role)}）不承担本议题确认；可查看共享文字与理由，但看不到各岗位私密底线。</div>
          )}
        </>
      )}
    </div>
  )
}

/* ============================= 落稿与最终确认 ============================= */
function FinalTab({ d, account, doc, busy, run, reload, onListChange, closed, done, pendingRerun, allConfirmed, adopted }: {
  d: TopicDetail; account: Account; doc: ContractDoc; busy: string | null
  run: (k: string, fn: () => Promise<any>, ok: string) => Promise<void>
  reload: () => Promise<void>; onListChange: () => Promise<void>
  closed: boolean; done: boolean; pendingRerun: boolean; allConfirmed: boolean; adopted: TopicProposal | null
}) {
  const [preview, setPreview] = useState<TopicPreview | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  async function loadPreview() {
    setPreviewLoading(true)
    try { setPreview(await api.topicPreview(d.topic.id)) } catch (e: any) { toast(e.message, 'error') } finally { setPreviewLoading(false) }
  }
  const isOfficer = account.role === 'officer'
  return (
    <div>
      <div className="private-banner">落稿只把议题候选写进工作稿（同一条款文字 + 声明的前提变量）；它不会替主任务提交审核/批准。外发仍走主任务批准与对方完整接受，内部确认不等于对方同意。</div>

      {pendingRerun && <div className="topic-warn">议题待重核：被引用定义/依据已变化，相关岗需重新确认后才能落稿。</div>}

      <div className="flex gap-8 wrap mt-8">
        <Button onClick={() => run('close', () => api.closeTopic(d.topic.id), '相关岗已在同一最终文字上确认，议题可落稿')}
          disabled={!isOfficer || closed || done || pendingRerun || !d.candidate || !allConfirmed}>
          完成议题确认（全部相关岗同一文字）
        </Button>
        <Button variant="success" onClick={() => run('deploy', () => api.deployTopic(d.topic.id), '候选已写入工作稿；外发仍需主任务批准')}
          disabled={!isOfficer || done || d.topic.status !== 'confirmed' || pendingRerun}>
          写入工作稿
        </Button>
        <Button variant="secondary" onClick={loadPreview} disabled={previewLoading}>最终外发预览</Button>
      </div>
      {!isOfficer && <div className="muted mt-8">落稿由采购经办执行；其它岗位负责的是本议题文字的确认。</div>}

      {preview && (
        <div className="grid grid-2 mt-16">
          <div className="card card-pad" style={{ boxShadow: 'none' }}>
            <div className="card-title" style={{ fontSize: 13.5 }}>当前会外发的文字（工作稿 {preview.outbound_clause_id}）</div>
            {preview.outbound_text ? <div className="topic-candidate-text"><Marked text={preview.outbound_text} doc={doc} /></div> : <div className="muted">—</div>}
            <div className="flex gap-6 wrap mt-8">
              <Badge tone={preview.approval.present ? 'green' : 'amber'}>业务批准{preview.approval.present ? '已匹配' : '未匹配（外发阻断）'}</Badge>
              <Badge tone="gray">R{preview.contract.work_revision}</Badge>
            </div>
          </div>
          <div className="card card-pad" style={{ boxShadow: 'none' }}>
            <div className="card-title" style={{ fontSize: 13.5 }}>议题候选</div>
            {preview.topic_candidate ? <div className="topic-candidate-text"><Marked text={preview.topic_candidate.text} doc={doc} /></div> : <div className="muted">—</div>}
            <div className="flex gap-6 wrap mt-8">
              <Badge tone={preview.candidate_in_draft ? 'green' : 'amber'}>{preview.candidate_in_draft ? '已在工作稿' : '未写入工作稿'}</Badge>
              <Badge tone={preview.topic_all_roles_confirmed ? 'green' : 'amber'}>相关岗{preview.topic_all_roles_confirmed ? '已确认' : '未全确认'}</Badge>
            </div>
          </div>
        </div>
      )}

      {d.topic.status === 'confirmed' && (
        <div className="readiness-banner readiness-ready mt-16"><div className="readiness-icon">✓</div>
          <div><b>全部相关岗已在同一最终文字上确认</b><div className="muted" style={{ fontSize: 12.5 }}>下一步由经办写入工作稿；写入后主任务批准会因代次变化而失效，需重新提交审核批准。</div></div>
        </div>
      )}
      {done && (
        <div className="card card-pad mt-16">
          <div className="card-title">最终确认范围（写入工作稿的文字与前提）</div>
          {d.candidate ? (
            <>
              <div className="topic-candidate-text"><Marked text={d.candidate.text} doc={doc} /></div>
              <div className="kv-grid mt-8">
                <dt>写入条款</dt><dd><code className="mono">{d.topic.deployed_clause_id || d.candidate.scope?.clause_id}</code></dd>
                <dt>必要前提</dt><dd>{d.candidate.premises.join('；') || '无'}</dd>
                <dt>候选哈希</dt><dd><code className="mono">{d.candidate.hash}</code></dd>
                <dt>各岗确认</dt><dd>{d.confirmations.filter((c) => c.candidate_hash === d.candidate!.hash && c.decision === 'accept').map((c) => c.role_name).join('、') || '—'}</dd>
              </div>
            </>
          ) : <div className="muted">无候选。</div>}
          {d.recheck_list.length > 0 && (
            <div className="mt-12">
              <div className="card-title" style={{ fontSize: 13.5 }}>偏差/变更记录（不会静默丢失）</div>
              {d.recheck_list.map((r: any, i: number) => (
                <div key={i} className="note-suggest"><Badge tone="amber">{r.kind}</Badge>{r.message || r.note} <span className="muted">{fmtTime(r.at)}</span></div>
              ))}
            </div>
          )}
          {d.topic.status === 'deployed' && d.confirmations.length > 0 && (
            <div className="topic-warn mt-12" style={{ background: 'var(--amber-soft)' }}>
              写入工作稿后工作代次已变化：若需对外发送，仍须重新提交整稿审核并由业务负责人批准；外部接受由对方独立作出。
            </div>
          )}
        </div>
      )}
    </div>
  )
}

/* ============================= 组稿弹窗 ============================= */
function AssembleModal({ open, onClose, d, doc, onDone }: { open: boolean; onClose: () => void; d: TopicDetail; doc: ContractDoc; onDone: () => Promise<void> }) {
  const active = d.proposals.filter((p) => p.status === 'submitted')
  const textCards = active.filter((p) => p.card.kind !== 'concern')
  const [mode, setMode] = useState<'custom' | 'adopt'>('custom')
  const [adoptIdx, setAdoptIdx] = useState<number>(textCards.length ? active.indexOf(textCards[0]) : -1)
  const [include, setInclude] = useState<number[]>([])
  const [text, setText] = useState('')
  const [premises, setPremises] = useState('')
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const [altDec, setAltDec] = useState<Record<string, { decision: 'chosen' | 'not_chosen'; reason: string }>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<any>(null)

  useEffect(() => {
    if (!open) return
    setMode('custom'); setAdoptIdx(textCards.length ? active.indexOf(textCards[0]) : -1)
    setInclude(textCards.length ? [active.indexOf(textCards[0])] : [])
    setText(textCards.length ? textCards[0].card.primary : '')
    setPremises(textCards.length ? (textCards[0].card.premises || []).join('；') : '')
    setReasons({}); setAltDec({}); setError(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const chosenAltSource = mode === 'adopt'
    ? active[adoptIdx]?.card.alternatives || []
    : textCards.find((p) => active.indexOf(p) === include[0])?.card.alternatives || []

  function pickAdopt(i: number) {
    setAdoptIdx(i); setText(active[i]?.card.primary || ''); setPremises((active[i]?.card.premises || []).join('；'))
  }
  function toggleInclude(i: number) {
    setInclude((xs) => xs.includes(i) ? xs.filter((x) => x !== i) : [...xs, i])
  }

  async function submit() {
    setBusy(true); setError(null)
    try {
      const body: any = {
        mode,
        proposal_reasons: active.reduce((m: any, p, i) => {
          const incId = mode === 'adopt' ? adoptIdx : i
          const isIncluded = mode === 'adopt' ? i === adoptIdx : include.includes(i)
          if (!isIncluded && reasons[p.id]?.trim()) m[p.id] = reasons[p.id].trim()
          return m
        }, {}),
        alternative_decisions: altDec,
        premises: premises.split(/[；;,\n]/).map((s) => s.trim()).filter(Boolean),
      }
      if (mode === 'adopt') { body.adopted_index = adoptIdx; body.text = text }
      else { body.include = include; body.text = text }
      await api.assembleTopic(d.topic.id, body)
      toast(mode === 'adopt' ? '已选用该建议原文作为唯一候选' : '已调和成唯一候选（含组合检查）', 'success', 6000)
      await onDone()
    } catch (e: any) { setError(e) } finally { setBusy(false) }
  }

  return (
    <Modal open={open} wide onClose={onClose} title="经办组稿：明确选用或调和成唯一候选"
      footer={<><Button variant="ghost" onClick={onClose}>取消</Button>
        <Button onClick={submit} disabled={busy}>{busy ? '组稿中…' : '形成唯一候选'}</Button></>}>
      <div className="private-banner">
        不得以最后保存者胜出；候选必须能解释每个相冲条件的取舍。选用别的岗位文字时，任何改写都会被视为改变其正在审的依据，相关岗需重看后才确认。
      </div>
      <div className="flex gap-6" style={{ marginBottom: 10 }}>
        <Button size="sm" variant={mode === 'custom' ? 'primary' : 'secondary'} onClick={() => setMode('custom')}>调和成新折中（保留原文+附加条件）</Button>
        <Button size="sm" variant={mode === 'adopt' ? 'primary' : 'secondary'} onClick={() => setMode('adopt')}>明确选用某岗位原文</Button>
      </div>

      <div className="card card-pad" style={{ boxShadow: 'none' }}>
        <div className="card-title" style={{ fontSize: 13.5 }}>各岗位独立建议（经办据此取舍）</div>
        {active.map((p, i) => {
          const isIncluded = mode === 'adopt' ? i === adoptIdx : include.includes(i)
          return (
            <div key={p.id} className="topic-alt" style={{ borderColor: isIncluded ? 'var(--green)' : '#f3c6c6' }}>
              <div className="flex gap-6 wrap center">
                <Badge tone={roleTone(p.role)}>{p.role_name}</Badge>
                <b>{p.card.title}</b>
                {p.card.kind === 'concern' && <Badge tone="amber">风险提示（只能参考，不能选用为文字）</Badge>}
                {mode === 'adopt'
                  ? (p.card.kind !== 'concern' && <Button size="sm" variant={adoptIdx === i ? 'success' : 'secondary'} onClick={() => pickAdopt(i)}>{adoptIdx === i ? '选用此条' : '改选此条'}</Button>)
                  : (p.card.kind !== 'concern' && <label className="checkbox-row"><input type="checkbox" checked={include.includes(i)} onChange={() => toggleInclude(i)} />包含其原文</label>)}
              </div>
              {p.card.primary && <div className="topic-proposal-text"><Marked text={p.card.primary} doc={doc} /></div>}
              {!isIncluded && mode === 'custom' && (
                <div className="field mt-8"><span className="field-label">未采原因（必填）</span>
                  <input value={reasons[p.id] || ''} onChange={(e) => setReasons((m) => ({ ...m, [p.id]: e.target.value }))} placeholder="例如：发货触发改为界面移交时点，不作为付款触发" /></div>
              )}
              {!isIncluded && mode === 'adopt' && i !== adoptIdx && (
                <div className="field mt-8"><span className="field-label">未采原因（必填）</span>
                  <input value={reasons[p.id] || ''} onChange={(e) => setReasons((m) => ({ ...m, [p.id]: e.target.value }))} placeholder="保留原因，不能覆盖" /></div>
              )}
            </div>
          )
        })}
      </div>

      <Field label={mode === 'adopt' ? '最终文字（默认选文原文；若额外追加条件，相关岗会被要求重看）' : '最终候选文字（须逐字包含所选建议原文；可追加条件）'}>
        <textarea rows={4} value={text} onChange={(e) => setText(e.target.value)} />
      </Field>
      <Field label="候选必要前提（变量取值，如 payment_days=30；组稿检查能否共存）">
        <input value={premises} onChange={(e) => setPremises(e.target.value)} />
      </Field>

      {chosenAltSource.length > 0 && (
        <div className="card card-pad" style={{ boxShadow: 'none' }}>
          <div className="card-title" style={{ fontSize: 13.5 }}>所选建议的互斥备选：逐条明确采纳/否决（不能只在卡上打勾）</div>
          {chosenAltSource.map((a, i) => (
            <div key={i} className="topic-alt">
              <Marked text={a} doc={doc} />
              <div className="flex gap-6 mt-8 wrap">
                <select style={{ maxWidth: 150 }} value={altDec[a]?.decision || ''} onChange={(e) => setAltDec((m) => ({ ...m, [a]: { decision: e.target.value as any, reason: m[a]?.reason || '' } }))}>
                  <option value="">选择…</option><option value="not_chosen">否决该备选</option><option value="chosen">采纳该备选</option>
                </select>
                <input style={{ maxWidth: 480 }} value={altDec[a]?.reason || ''} onChange={(e) => setAltDec((m) => ({ ...m, [a]: { decision: m[a]?.decision || 'not_chosen', reason: e.target.value } }))} placeholder="理由" />
              </div>
            </div>
          ))}
        </div>
      )}
      {error && <ErrorBox error={error} />}
    </Modal>
  )
}

/* ============================= 新增议题 ============================= */

function CreateTopicModal({ open, onClose, cid, clauses, onCreated }: {
  open: boolean; onClose: () => void; cid: string; clauses: ContractDoc['clauses']
  onCreated: (tid: string) => Promise<void>
}) {
  const [title, setTitle] = useState('')
  const [clause, setClause] = useState(clauses.find((c) => c.id === 'cl_pay')?.id || clauses[0]?.id || '')
  const [refClause, setRefClause] = useState(clauses.find((c) => c.id === 'cl_def')?.id || '')
  const [vars, setVars] = useState('payment_days, payment_amount')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<any>(null)
  useEffect(() => { if (open) { setTitle(''); setError(null) } }, [open])
  async function submit() {
    setBusy(true); setError(null)
    try {
      const d = await api.createTopic(cid, {
        title, scope: { clause_id: clause || null, reference_clause: refClause || null,
          variable_keys: vars.split(/[,，；;\n]/).map((s) => s.trim()).filter(Boolean), q: {} },
      })
      toast('议题已开启（独立建议模式）', 'success')
      await onCreated(d.topic.id)
    } catch (e: any) { setError(e) } finally { setBusy(false) }
  }
  return (
    <Modal open={open} onClose={onClose} title="发起跨岗位议题（独立建议模式）"
      footer={<><Button variant="ghost" onClick={onClose}>取消</Button>
        <Button onClick={submit} disabled={busy}>{busy ? '创建中…' : '创建议题'}</Button></>}>
      <div className="field-hint" style={{ marginBottom: 10 }}>
        议题围绕确切稳定条款 + 显式引用 + 具名变量发起；各相关岗在此写主张、理由与仅本岗位可见的让步底线。
      </div>
      <Field label="议题标题"><input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="例如：付款触发与期限：验收后三十日 / 发货后十日" /></Field>
      <Field label="责任稳定条款">
        <select value={clause} onChange={(e) => setClause(e.target.value)}>
          {clauses.map((c, i) => <option key={c.id} value={c.id}>第{i + 1}条《{c.title}》（{c.id}）</option>)}
        </select>
      </Field>
      <Field label="所引用定义（变化时本议题须重核）">
        <select value={refClause} onChange={(e) => setRefClause(e.target.value)}>
          <option value="">— 无 —</option>
          {clauses.map((c, i) => <option key={c.id} value={c.id}>第{i + 1}条《{c.title}》（{c.id}）</option>)}
        </select>
      </Field>
      <Field label="相关变量（逗号分隔）"><input value={vars} onChange={(e) => setVars(e.target.value)} /></Field>
      {error && <ErrorBox error={error} />}
    </Modal>
  )
}

/* ============================= 样式补充 ============================= */

/* ============================= 议题工作区 ============================= */
function TopicWorkarea({ d, account, cid, doc, busy, run, reload, onListChange }: {
  d: TopicDetail; account: Account; cid: string; doc: ContractDoc; busy: string | null
  run: (key: string, fn: () => Promise<any>, okMsg: string) => Promise<void>
  reload: () => Promise<void>; onListChange: () => Promise<void>
}) {
  const t = d.topic
  const role = account.role
  const [tab, setTab] = useState('props')
  const [assembleOpen, setAssembleOpen] = useState(false)
  const [exportOpen, setExportOpen] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [preview, setPreview] = useState<TopicPreview | null>(null)
  const [exportData, setExportData] = useState<TopicExport | null>(null)
  const [probeOpen, setProbeOpen] = useState(false)
  const [probe, setProbe] = useState<any>(null)
  const closed = ['confirmed', 'closed', 'deployed', 'terminated'].includes(t.status)
  const active = d.proposals.filter((p) => p.status === 'submitted')
  const adopted = d.decision.adopted_id ? d.proposals.find((p) => p.id === d.decision.adopted_id) || null : null
  const confHash = d.candidate?.hash
  const myConf = confHash ? d.confirmations.find((c) => c.role === role && c.candidate_hash === confHash) : undefined
  const required = d.role_status.filter((r) => r.is_required)
  const allConfirmed = required.length > 0 && required.every((r) => r.confirmed)
  const pendingRerun = d.rerun.pending === 1
  const done = ['confirmed', 'closed', 'deployed'].includes(t.status)

  async function openPreview() {
    try { setPreview(await api.topicPreview(t.id)); setPreviewOpen(true) } catch (e: any) { toast(e.message, 'error') }
  }
  async function openExport() {
    try { setExportData(await api.exportTopic(t.id)); setExportOpen(true) } catch (e: any) { toast(e.message, 'error') }
  }
  async function openPrivate() {
    setProbeOpen(true); setProbe(null)
    try { setProbe(await api.topicPrivate(t.id)) } catch (e: any) { setProbe({ error: e.message }) }
  }
  void openPrivate

  return (
    <>
      <div className="card card-pad">
        <div className="flex between wrap gap-8">
          <div>
            <div className="flex gap-8 center wrap">
              <h2 style={{ margin: 0, fontSize: 19 }}>{t.title}</h2>
              <Badge tone={statusTone(t.status)}>{STATUS_LABEL[t.status] || t.status}</Badge>
              {pendingRerun && <Badge tone="red">待重核</Badge>}
              <Badge tone="gray">独立建议</Badge>
            </div>
            <div className="page-subtitle">
              责任条款 <code className="mono">{d.topic.scope?.clause_id || '—'}</code> ·
              引用 <code className="mono">{d.topic.scope?.reference_clause || '—'}</code> ·
              变量 {(d.topic.scope?.variable_keys || []).join('、') || '—'} ·
              每岗可推进时间 {JSON.stringify(d.clock.by_role)}
            </div>
          </div>
          <div className="flex gap-6 wrap">
            <Button size="sm" variant="secondary" onClick={openPreview}>最终外发预览</Button>
            <Button size="sm" variant="secondary" onClick={openExport}>导出共享建议</Button>
            {d.my_can_act && (
              <Button size="sm" variant="secondary" onClick={openPrivate}>本岗位私密底线</Button>
            )}
            <OffboardControl onChanged={onListChange} />
          </div>
        </div>

        {d.topic.scope?.q && (
          <div className="topic-q">
            <div className="topic-q-title">经办发起的内部协商问题</div>
            <div className="muted" style={{ fontSize: 12.5 }}>{d.topic.scope.q.alternative || d.topic.scope.q.text}</div>
            {d.topic.scope.q.comparison && <div className="topic-q-note">{d.topic.scope.q.comparison}</div>}
          </div>
        )}

        {pendingRerun && (
          <div className="topic-warn">
            <b>该议题需要重核：</b>{d.rerun.reason}
            <div className="muted" style={{ fontSize: 12.5 }}>
              引用它的付款议题因定义变化需要重看；与验收/付款无关的保密议题不会被无故取消。
              {role === 'officer' && <><br /><Button size="sm" variant="secondary" className="mt-8" style={{ marginTop: 8 }}
                onClick={() => run('recheck', () => api.recheckTopic(t.id, '经办已在最新依据上重核'), '已标记重核完成，相关岗需重新确认')}>
                标记已在最新依据上重核</Button></>}
            </div>
          </div>
        )}

        <div className="topic-steps">
          <span className={cn('step', active.length > 0 && 'done')}>① 各岗位并行写独立建议</span>
          <span className={cn('step', !!d.candidate && 'done')}>② 经办选用/调和唯一候选</span>
          <span className={cn('step', confHash && allConfirmed && 'done')}>
            ③ 相关岗在同一文字+前提上确认{confHash ? `（${d.confirmations.filter((c) => c.candidate_hash === confHash && c.decision === 'accept').length}/${required.length}）` : ''}
          </span>
          <span className={cn('step', !!t.deployed_at && 'done')}>④ 写入工作稿（外发另走主任务批准）</span>
        </div>
      </div>

      <div className="card card-pad mt-12">
        <Tabs active={tab} onChange={setTab} tabs={[
          { key: 'props', label: `岗位建议 ${active.length}` },
          { key: 'analysis', label: '组合冲突与前提', badge: (d.analysis.clause_conflicts.length + d.analysis.premise_conflicts.length + d.analysis.amount_conflicts.length) || undefined, tone: 'red' },
          { key: 'candidate', label: '经办组稿与唯一候选' },
          { key: 'confirm', label: '相关岗确认', badge: confHash && !allConfirmed ? (required.filter((r) => !r.confirmed).length) : undefined, tone: 'red' },
          { key: 'final', label: '落稿与最终确认范围' },
        ]} />

        {tab === 'props' && <PropsTab d={d} account={account} doc={doc} closed={closed} busy={busy} run={run} reload={reload} />}
        {tab === 'analysis' && <AnalysisTab d={d} doc={doc} />}
        {tab === 'candidate' && <CandidateTab d={d} doc={doc} adopted={adopted} busy={busy} run={run}
          canAssemble={d.can_assemble && !closed && !done && !pendingRerun}
          onAssemble={() => setAssembleOpen(true)} />}
        {tab === 'confirm' && <ConfirmTab d={d} account={account} doc={doc} myConf={myConf} required={required}
          allConfirmed={allConfirmed} busy={busy} run={run} closed={closed} done={done} pendingRerun={pendingRerun} />}
        {tab === 'final' && <FinalTab d={d} account={account} doc={doc} busy={busy} run={run} reload={reload}
          onListChange={onListChange} closed={closed} done={done} pendingRerun={pendingRerun} allConfirmed={allConfirmed} adopted={adopted} />}
      </div>

      {d.candidate && (
        <div className="card card-pad mt-12">
          <div className="card-title">当前唯一候选（各岗确认所指向的那份文字）</div>
          <div className="topic-candidate-text"><Marked text={d.candidate.text} doc={doc} /></div>
          <div className="flex gap-6 wrap mt-8">
            <Badge tone="blue">候选哈希 {d.candidate.hash.slice(0, 12)}…</Badge>
            <Badge tone={d.candidate.origin === 'custom' ? 'amber' : 'purple'}>{d.candidate.origin_note}</Badge>
            {d.candidate.premises.map((p, i) => <Badge key={i} tone="gray">前提 {p}</Badge>)}
            {d.composition?.origin === 'custom' && <Badge tone="red">已组合检查：不同建议前提须能共存</Badge>}
          </div>
          {d.decision.conflicts.length > 0 && (
            <div className="problem-panel mt-12"><div className="problem-panel-title">决策仍不完整</div>
              <ul className="problem-list">{d.decision.conflicts.map((c: any, i) => (
                <li key={i} className="problem-warning"><Badge tone="amber">{c.code}</Badge>{' '}<span>{c.message}</span></li>
              ))}</ul></div>
          )}
        </div>
      )}

      <AssembleModal open={assembleOpen} onClose={() => setAssembleOpen(false)} d={d} doc={doc}
        onDone={async () => { setAssembleOpen(false); await reload(); await onListChange() }} />

      <Modal open={previewOpen} wide onClose={() => setPreviewOpen(false)} title="最终外发预览（外发文字 vs 议题候选）">
        {preview && (
          <div>
            <div className="topic-warn">外发仍走主任务批准与对方完整接受；内部确认不等于对方同意，内部妥协也不自动并入已发稿。</div>
            <div className="grid grid-2 mt-12">
              <div className="card card-pad" style={{ boxShadow: 'none' }}>
                <div className="card-title">真正会外发的文字（取自工作稿 {preview.outbound_clause_id}）</div>
                {preview.outbound_text
                  ? <div className="topic-candidate-text"><Marked text={preview.outbound_text} doc={doc} /></div>
                  : <div className="muted">—</div>}
                <div className="muted mt-8" style={{ fontSize: 12 }}>工作代次 R{preview.contract.work_revision} · 业务批准
                  {preview.approval.present ? '已匹配' : '未匹配（外发会被主任务闸门阻断）'}</div>
              </div>
              <div className="card card-pad" style={{ boxShadow: 'none' }}>
                <div className="card-title">议题唯一候选（仅写入工作稿后才外发）</div>
                {preview.topic_candidate ? (
                  <>
                    <div className="topic-candidate-text"><Marked text={preview.topic_candidate.text} doc={doc} /></div>
                    <div className="flex gap-6 wrap mt-8">
                      <Badge tone={preview.candidate_in_draft ? 'green' : 'amber'}>{preview.candidate_in_draft ? '与工作稿一致' : '尚未写入工作稿'}</Badge>
                      <Badge tone={preview.topic_all_roles_confirmed ? 'green' : 'amber'}>相关岗{preview.topic_all_roles_confirmed ? '已全部确认' : '未全确认'}</Badge>
                    </div>
                  </>
                ) : <div className="muted">尚未形成候选。</div>}
              </div>
            </div>
            {preview.external_reply_pending && (
              <div className="private-banner mt-12">
                对方回稿与内部未完建议同时存在：两来源分别保留；当前外发候选以外发文字为准，未完成内部意见不混进已发稿。
                {preview.external_replys.map((x) => <span key={x.package_id}> 外部回稿 {x.package_id.slice(0, 10)}…（{x.format}）</span>)}
              </div>
            )}
            {preview.warnings.length > 0 && (
              <div className="problem-panel mt-12"><div className="problem-panel-title">预览提示</div>
                <ul className="problem-list">{preview.warnings.map((w, i) => <li key={i} className="problem-warning"><Badge tone="amber">提示</Badge>{' '}<span>{w}</span></li>)}</ul></div>
            )}
            {preview.other_topics?.length > 0 && (
              <div className="mt-12">
                <div className="card-title" style={{ fontSize: 13.5 }}>其他未完成议题（不并入本次外发）</div>
                {preview.other_topics.map((x: any) => (
                  <div key={x.id} className="muted" style={{ fontSize: 12.5 }}>
                    {x.title}：{STATUS_LABEL[x.status] || x.status}{x.pending_rerun ? '（待重核）' : ''}
                  </div>
                ))}
              </div>
            )}
            <div className="privacy-banner" style={{ marginTop: 12 }}>{preview.privacy_notice}</div>
          </div>
        )}
      </Modal>

      <Modal open={exportOpen} wide onClose={() => setExportOpen(false)} title="导出：可共享建议文字与理由（不含岗位私密底线）">
        {exportData && (
          <div>
            <div className="private-banner">导出只含各岗位可共享的主张、文字、理由与前提；不含岗位私密理由、让步底线或取舍顺序。</div>
            <table className="ops-table">
              <thead><tr><th>岗位</th><th>主张</th><th>文字</th><th>可共享理由</th><th>前提</th></tr></thead>
              <tbody>
                {exportData.proposals.map((p, i) => (
                  <tr key={i}>
                    <td><Badge tone={roleTone(p.role)}>{p.role_name}</Badge></td>
                    <td>{p.title}</td>
                    <td style={{ maxWidth: 340 }}><Marked text={p.primary} doc={doc} /></td>
                    <td style={{ maxWidth: 340 }}>{p.reason}</td>
                    <td>{p.premises.join('；') || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {exportData.candidate && (
              <div className="mt-12"><div className="card-title" style={{ fontSize: 13.5 }}>当前唯一候选</div>
                <div className="topic-candidate-text"><Marked text={exportData.candidate.text} doc={doc} /></div></div>
            )}
            <div className="flex gap-8 mt-12">
              <Button size="sm" variant="secondary" onClick={() => {
                const blob = new Blob([JSON.stringify(exportData, null, 2)], { type: 'application/json' })
                const url = URL.createObjectURL(blob)
                const a = document.createElement('a')
                a.href = url; a.download = `topic-shared-${t.id}.json`; a.click()
                setTimeout(() => URL.revokeObjectURL(url), 3000)
              }}>下载共享建议 JSON</Button>
            </div>
          </div>
        )}
      </Modal>

      <Modal open={probeOpen} wide onClose={() => setProbeOpen(false)} title="本岗位私密底线（只限本岗位自己可见）">
        {!probe ? <Spinner label="读取…" /> : probe.error ? <ErrorBox error={{ message: probe.error }} /> : (
          <div>
            <div className="private-banner">{probe.scope}</div>
            {(probe.items || []).map((x: any) => (
              <div key={x.proposal_id} className="note-card" style={{ marginBottom: 10 }}>
                <div className="note-head"><Badge tone={roleTone(x.role)}>{x.role_name}</Badge>{' '}<b>{x.author_name}</b>{' '}
                  <Badge tone="purple">私密 · 只限本岗位</Badge></div>
                {x.private.bottom_line && <div className="note-body">让步底线：{x.private.bottom_line}</div>}
                {x.private.tradeoff && <div className="note-suggest">可交换条件：{x.private.tradeoff}</div>}
                {x.private.private_reason && <div className="note-body muted">私密理由：{x.private.private_reason}</div>}
              </div>
            ))}
            {(!probe.items || probe.items.length === 0) && <div className="muted">当前身份没有可读取的岗位私密底线。</div>}
          </div>
        )}
      </Modal>
    </>
  )
}

function OffboardControl({ onChanged }: { onChanged: () => Promise<void> }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('岗位离职，权限回收')
  const [target, setTarget] = useState('acc_finance')
  async function submit() {
    try { await api.offboard(target, reason); toast('已回收该岗位权限（既有建议保留，本人不能再读取或确认）', 'success'); setOpen(false); await onChanged() }
    catch (e: any) { toast(e.message, 'error') }
  }
  return (
    <>
      <Button size="sm" variant="ghost" onClick={() => setOpen(true)}>演示：岗位离职权限回收</Button>
      <Modal open={open} onClose={() => setOpen(false)} title="岗位离职权限回收（仅业务负责人）"
        footer={<><Button variant="ghost" onClick={() => setOpen(false)}>取消</Button>
          <Button variant="danger" onClick={submit}>回收该账号权限</Button></>}>
        <div className="private-banner">仅对法务/财务/业务负责人演示；回收后该账号无法登录/读取/确认任何议题，未完成确认失效，既有建议与可共享理由保留在岗位档案。</div>
        <Field label="目标账号">
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="acc_legal">法务 · 李慎言</option>
            <option value="acc_finance">财务 · 孙予安</option>
            <option value="acc_approver">业务负责人 · 赵宏图</option>
          </select>
        </Field>
        <Field label="原因"><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </Modal>
    </>
  )
}

/* ============================= 岗位建议 ============================= */
function PropsTab({ d, account, doc, closed, busy, run, reload }: {
  d: TopicDetail; account: Account; doc: ContractDoc; closed: boolean; busy: string | null
  run: (k: string, fn: () => Promise<any>, ok: string) => Promise<void>; reload: () => Promise<void>
}) {
  const [formOpen, setFormOpen] = useState(false)
  const canPost = d.my_can_act && !closed
  return (
    <div>
      <div className="private-banner">🔒 每张建议分两张表存储：<b>主张/文字/可共享理由</b>（相关岗位可见）与<b>让步底线/私密理由/取舍顺序</b>（只限提出该建议的本岗位自己可见；经办、其它岗位、外部账号从任何接口/导出/错误信息都读不到）。</div>
      <div className="flex between center wrap" style={{ marginBottom: 10 }}>
        <span className="muted" style={{ fontSize: 12.5 }}>各岗位并行独立写建议，不互相覆盖；经办明确选用或调和，不能以最后保存者胜出。</span>
        {canPost && <Button size="sm" onClick={() => setFormOpen(true)}>＋ 提交本岗位建议</Button>}
      </div>
      {d.proposals.map((p) => <ProposalCard key={p.id} p={p} d={d} doc={doc} closed={closed}
        canWithdraw={p.author_id === account.id && !closed} busy={busy} run={run} />)}
      {d.proposals.length === 0 && <div className="muted">暂无建议。</div>}
      {canPost && formOpen && (
        <ProposalForm topicId={d.topic.id} role={account.role} clauses={doc.clauses} onCancel={() => setFormOpen(false)}
          onDone={async () => { setFormOpen(false); await reload() }} />
      )}
    </div>
  )
}

function ProposalCard({ p, d, doc, closed, canWithdraw, busy, run }: {
  p: TopicProposal; d: TopicDetail; doc: ContractDoc; closed: boolean; canWithdraw: boolean
  busy: string | null; run: (k: string, fn: () => Promise<any>, ok: string) => Promise<void>
}) {
  const decidedReason = p.decided?.reason
  const tone = p.status === 'submitted' ? 'gray' : p.status === 'withdrawn' ? 'gray' : p.status === 'adopted' ? 'green' : 'amber'
  const kindLabel: Record<string, string> = { text: '建议文字', mutex: '互斥条件', concern: '风险提示' }
  return (
    <div className="topic-proposal">
      <div className="topic-proposal-head">
        <Badge tone={roleTone(p.role)}>{p.role_name}</Badge>{' '}
        <b>{p.card.title}</b>{' '}
        <Badge tone="gray">{kindLabel[p.card.kind] || p.card.kind}</Badge>{' '}
        {p.card.clause_id && <Badge tone="blue">{p.card.clause_id}</Badge>}
        <Badge tone={tone as any}>{p.status === 'submitted' ? '待经办取舍' : p.status === 'withdrawn' ? '已撤回' : p.status === 'adopted' ? '已选用' : '未采用（保留原因）'}</Badge>
        <span className="muted" style={{ fontSize: 11.5, marginLeft: 'auto' }}>{p.author_name} · {fmtTime(p.created_at)}</span>
      </div>
      {p.card.primary && <div className="topic-proposal-text"><Marked text={p.card.primary} doc={doc} /></div>}
      <div className="topic-reason"><span className="muted">可共享理由（所有岗位可见）：</span>{p.card.reason}</div>
      {(p.card.premises.length > 0 || p.card.trigger || p.card.amount) && (
        <div className="flex gap-6 wrap mt-8">
          {p.card.premises.map((x, i) => <Badge key={i} tone="gray">前提 {x}</Badge>)}
          {p.card.trigger && <Badge tone="cyan">触发 {p.card.trigger}</Badge>}
          {p.card.amount && <Badge tone="green">金额 {p.card.amount}</Badge>}
        </div>
      )}
      {p.card.alternatives.length > 0 && (
        <details>
          <summary className="link-like" style={{ fontSize: 12.5 }}>互斥备选 {p.card.alternatives.length} 条（采用时须逐条给出采纳/否决理由）</summary>
          {p.card.alternatives.map((a, i) => (
            <div key={i} className="topic-alt"><Marked text={a} doc={doc} />
              {d.composition?.alternative_decisions?.[a] && (
                <Badge tone={d.composition.alternative_decisions[a].decision === 'chosen' ? 'green' : 'gray'}>
                  {d.composition.alternative_decisions[a].decision === 'chosen' ? '已采纳' : '已否决'}：{d.composition.alternative_decisions[a].reason}
                </Badge>
              )}
            </div>
          ))}
        </details>
      )}
      {decidedReason && <div className="note-suggest">未采原因：{decidedReason}</div>}
      {p.private_visible && p.private && (p.private.bottom_line || p.private.private_reason || p.private.tradeoff) && (
        <details className="topic-private">
          <summary>🔒 本岗位私密信息（不共享给其它岗位/外部）</summary>
          {p.private.bottom_line && <div className="note-body">让步底线：{p.private.bottom_line}</div>}
          {p.private.tradeoff && <div className="note-suggest">可交换：{p.private.tradeoff}</div>}
          {p.private.private_reason && <div className="muted" style={{ fontSize: 12.5 }}>私密理由：{p.private.private_reason}</div>}
        </details>
      )}
      {!p.private_visible && <div className="muted" style={{ fontSize: 11.5 }}>该岗位的私密底线/理由不在你的可见范围。</div>}
      {canWithdraw && p.status === 'submitted' && (
        <div className="mt-8">
          <Button size="sm" variant="ghost" disabled={busy === `wd-${p.id}`}
            onClick={() => run(`wd-${p.id}`, () => api.withdrawProposal(d.topic.id, p.id), '已撤回本岗位建议（事实保留）')}>
            {busy === `wd-${p.id}` ? '撤回中…' : '撤回建议'}
          </Button>
        </div>
      )}
    </div>
  )
}

function ProposalForm({ topicId, role, clauses, onCancel, onDone }: {
  topicId: string; role: string; clauses: ContractDoc['clauses']; onCancel: () => void; onDone: () => Promise<void>
}) {
  const [form, setForm] = useState<any>({
    kind: 'text', clause_id: clauses.find((c) => c.id === 'cl_pay')?.id || '', title: '', primary: '',
    alternativesText: '', reason: '', premisesText: '', trigger: '', amount: '',
    bottom_line: '', tradeoff: '', private_reason: '',
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<any>(null)
  function f(k: string, v: any) { setForm((x: any) => ({ ...x, [k]: v })) }
  const needPrimary = form.kind !== 'concern'
  async function submit() {
    setBusy(true); setError(null)
    try {
      await api.addProposal(topicId, {
        kind: form.kind, clause_id: form.clause_id || null, title: form.title, primary: needPrimary ? form.primary : '',
        alternatives: form.alternativesText.split('\n').map((s: string) => s.trim()).filter(Boolean),
        reason: form.reason,
        premises: form.premisesText.split(/[；;,\n]/).map((s: string) => s.trim()).filter(Boolean),
        trigger: form.trigger, amount: form.amount,
        bottom_line: form.bottom_line, tradeoff: form.tradeoff, private_reason: form.private_reason,
      })
      toast('建议已提交；主张与理由共享，底线仅本岗位可见', 'success')
      await onDone()
    } catch (e: any) { setError(e) } finally { setBusy(false) }
  }
  return (
    <div className="card card-pad mt-12" style={{ background: '#fbfcfe' }}>
      <div className="card-title">提交本岗位建议（{roleLabel(role)}）</div>
      <div className="grid grid-2" style={{ gap: 10 }}>
        <Field label="建议类型">
          <select value={form.kind} onChange={(e) => f('kind', e.target.value)}>
            <option value="text">建议文字（可被采用/组稿）</option>
            <option value="concern">风险提示（不被采用为文字）</option>
          </select>
        </Field>
        <Field label="责任稳定条款">
          <select value={form.clause_id} onChange={(e) => f('clause_id', e.target.value)}>
            <option value="">— 合同级/无具体条款 —</option>
            {clauses.map((c, i) => <option key={c.id} value={c.id}>第{i + 1}条《{c.title}》（{c.id}）</option>)}
          </select>
        </Field>
      </div>
      <Field label="标题主张"><input value={form.title} onChange={(e) => f('title', e.target.value)} placeholder="例如：验收合格后三十日付款" /></Field>
      {needPrimary && <Field label="期望被采用的条款文字（可用 ⟦v:key⟧ / ⟦r:id⟧；不能改写其它岗位正在审的依据）">
        <textarea rows={3} value={form.primary} onChange={(e) => f('primary', e.target.value)} />
      </Field>}
      <Field label="互斥备选（每行一条，可为空）"><textarea rows={2} value={form.alternativesText} onChange={(e) => f('alternativesText', e.target.value)} /></Field>
      <Field label="可共享理由（其它岗位可见，必需）"><textarea rows={2} value={form.reason} onChange={(e) => f('reason', e.target.value)} /></Field>
      <Field label="成立前提（每行一条，如 payment_days=30；组合时检查能否共存）"><input value={form.premisesText} onChange={(e) => f('premisesText', e.target.value)} /></Field>
      <div className="grid grid-2" style={{ gap: 10 }}>
        <Field label="触发条件"><input value={form.trigger} onChange={(e) => f('trigger', e.target.value)} /></Field>
        <Field label="金额"><input value={form.amount} onChange={(e) => f('amount', e.target.value)} /></Field>
      </div>
      <div className="private-banner">以下为岗位私密区：只存 private_json，不进共享建议/导出/外发，外部账号与其它岗位读不到。</div>
      <Field label="让步底线（私密）"><textarea rows={2} value={form.bottom_line} onChange={(e) => f('bottom_line', e.target.value)} /></Field>
      <Field label="可交换条件（私密）"><input value={form.tradeoff} onChange={(e) => f('tradeoff', e.target.value)} /></Field>
      <Field label="私密理由 / 取舍顺序"><textarea rows={2} value={form.private_reason} onChange={(e) => f('private_reason', e.target.value)} /></Field>
      {error && <ErrorBox error={error} />}
      <div className="flex gap-8"><Button onClick={submit} disabled={busy}>{busy ? '提交中…' : '提交建议'}</Button>
        <Button variant="ghost" onClick={onCancel}>取消</Button></div>
    </div>
  )
}
