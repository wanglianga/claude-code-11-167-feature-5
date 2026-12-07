import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api, ApiClientError } from '../api'
import { useAuth } from '../auth'
import { toast } from '../components/Toast'
import { Badge, Button, ConfirmDialog, Empty, ErrorBox, Field, Modal, Spinner, Tabs } from '../components/ui'
import { DiffReportView, DocumentView } from '../components/DiffView'
import { cn, extractRefIds, extractVarKeys, fmtTime, renderTokens, STATUS_LABEL } from '../protocol'
import { downloadPackageFile } from '../download'
import type { ContractDetailInternal, DiffReport, Problem } from '../types'

type RightTab = 'vars' | 'refs' | 'notes' | 'records'

export default function Editor() {
  const { cid = '' } = useParams()
  const nav = useNavigate()
  const { account } = useAuth()
  const canEdit = account?.role === 'officer'
  const [detail, setDetail] = useState<ContractDetailInternal | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [rightTab, setRightTab] = useState<RightTab>('vars')
  const [validation, setValidation] = useState<any | null>(null)
  const [diffOpen, setDiffOpen] = useState(false)
  const [diffData, setDiffData] = useState<DiffReport | null>(null)
  const [diffLoading, setDiffLoading] = useState(false)
  const [sendOpen, setSendOpen] = useState(false)
  const [exitOpen, setExitOpen] = useState(false)
  const [exitReason, setExitReason] = useState('我方决定退出本次协商（演示）')
  const [busy, setBusy] = useState(false)

  const reload = useCallback(async () => {
    try {
      const d = await api.getContract(cid) as ContractDetailInternal
      setDetail(d)
      setLoadError(null)
      setSelectedId((prev) => {
        if (prev && d.clauses.some((c) => c.id === prev)) return prev
        return d.clauses[0]?.id ?? null
      })
      return d
    } catch (e: any) {
      setLoadError(e.message)
      return null
    }
  }, [cid])

  const loadValidation = useCallback(async () => {
    try { setValidation(await api.validation(cid)) } catch { /* 校验失败不阻塞页面 */ }
  }, [cid])

  useEffect(() => { void reload().then(() => { void loadValidation() }) }, [reload, loadValidation])

  const doc = useMemo(() => detail ? {
    title: detail.contract.title, party_a: detail.contract.party_a, party_b: detail.contract.party_b,
    variables: detail.variables.map((v) => ({ key: v.key, label: v.label, kind: v.kind, value: v.value, unit: v.unit, source_clause_id: v.source_clause_id })),
    clauses: detail.clauses.map((c) => ({ id: c.id, title: c.title, text: c.text })),
  } : null, [detail])

  const selected = detail?.clauses.find((c) => c.id === selectedId) ?? null
  const selectedNo = detail ? detail.clauses.findIndex((c) => c.id === selectedId) + 1 : 0
  const latestReview = detail?.review_rounds?.[detail.review_rounds.length - 1] ?? null
  const approvedCurrent = !!latestReview && latestReview.decision === 'approved'
    && latestReview.work_revision === detail?.contract.work_revision
    && latestReview.work_hash === validation?.doc_hash

  async function refreshAll() {
    await reload()
    await loadValidation()
  }

  async function openDiff() {
    setDiffOpen(true)
    setDiffLoading(true)
    try { setDiffData(await api.workingDiff(cid)) } catch (e: any) { toast(e.message, 'error') }
    finally { setDiffLoading(false) }
  }

  async function doExit() {
    setBusy(true)
    try {
      await api.exitContract(cid, exitReason)
      toast('已退出协商，合同与历史事实保留', 'success')
      nav('/')
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(false); setExitOpen(false) }
  }

  if (loadError) return <div className="main"><ErrorBox error={{ message: loadError }} onRetry={reload} /></div>
  if (!detail || !doc) return <div className="main"><Spinner label="加载合同工作稿…" /></div>

  const blocking = (validation?.problems ?? []).filter((p: Problem) => p.severity === 'error')
  const inboxBaselineOk = !!detail.inbox && detail.inbox.cleared === 0 && !!detail.inbox.current_snapshot_id

  return (
    <div className="main" style={{ maxWidth: 1680 }}>
      <div className="page-header">
        <div>
          <div className="flex gap-8 center wrap">
            <h1 className="page-title" style={{ margin: 0 }}>{detail.contract.title}</h1>
            <Badge tone={( { drafting: 'gray', negotiating: 'blue', ready_to_finalize: 'amber', finalized: 'green', terminated: 'red' } as any)[detail.contract.status] || 'gray'}>
              {STATUS_LABEL[detail.contract.status] || detail.contract.status}
            </Badge>
          </div>
          <div className="page-subtitle">
            <code className="mono">{detail.contract.code}</code> · 工作代次 R{detail.contract.work_revision} ·
            稳定条款 id 为永久身份，左侧“第 N 条”仅为当前显示顺序 · {fmtTime(detail.contract.updated_at)}
          </div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={openDiff}>📊 差异与受影响引用</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/topics`)}>🧩 跨岗位议题</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/review`)}>⚖️ 内部审核（法务/批准）</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/inbox`)}>📥 回稿收件</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/final`)}>📜 定稿预览</Button>
          {canEdit && detail.contract.status !== 'terminated' && detail.contract.status !== 'finalized' && (
            <Button variant="danger" onClick={() => setExitOpen(true)}>退出协商</Button>
          )}
        </div>
      </div>

      {!canEdit && (
        <div className="private-banner">
          当前账号为「{account?.display_name}（{account?.role}）」，工作稿只读；修改条款请由采购经办操作，审核与批准请前往「内部审核」页。
        </div>
      )}
      <div className="flex gap-8 wrap" style={{ marginBottom: 12 }}>
        <Badge tone={approvedCurrent ? 'green' : 'amber'}>
          {approvedCurrent ? `✅ 当前稿（代次 ${detail.contract.work_revision}）已经业务批准` : `⏳ 当前代次 ${detail.contract.work_revision} 尚未获得匹配的业务批准`}
        </Badge>
        {blocking.length > 0
          ? <Badge tone="red">完整性阻断 {blocking.length} 项（发送将被拒绝）</Badge>
          : <Badge tone="green">完整性校验通过</Badge>}
        {detail.supplement_requested && <Badge tone="red">对方请求补送完整稿（基线缺失）</Badge>}
        {detail.readiness.ready && <Badge tone="green">双方已就 {detail.readiness.hash?.slice(0, 10)}… 同稿接受，可定稿</Badge>}
      </div>

      <div className="editor-layout">
        {/* 左：稳定条款列表 */}
        <aside className="editor-col">
          <div className="card card-pad">
            <div className="card-title between">
              <span>稳定条款（{detail.clauses.length}）</span>
              {canEdit && <Button size="sm" onClick={() => setRightTab('refs')}>校验</Button>}
            </div>
            <div className="clause-list">
              {detail.clauses.map((c, i) => {
                const refs = extractRefIds(c.text)
                const vars = extractVarKeys(c.text)
                const dangling = (validation?.problems ?? []).some((p: Problem) => p.code === 'E_DANGLING_REF' && p.clause_id === c.id)
                return (
                  <div key={c.id} className={cn('clause-item', selectedId === c.id && 'active')} onClick={() => setSelectedId(c.id)}>
                    <div className="ci-row1">
                      <span className="ci-no">第{i + 1}条</span>
                      <span className="ci-title">{c.title}</span>
                      {canEdit && (
                        <span className="ci-actions" onClick={(e) => e.stopPropagation()}>
                          <button className="mini-btn" title="上移" onClick={() => api.moveClause(cid, c.id, 'up').then(refreshAll).catch((e) => toast(e.message, 'error'))}>↑</button>
                          <button className="mini-btn" title="下移" onClick={() => api.moveClause(cid, c.id, 'down').then(refreshAll).catch((e) => toast(e.message, 'error'))}>↓</button>
                          <button className="mini-btn danger" title="删除条款（若被引用将留悬空，发送会阻断）"
                            onClick={() => { if (confirm(`删除稳定条款 ${c.id}「${c.title}」？\n若其他条款仍以 ⟦r:${c.id}⟧ 引用它，将产生悬空引用并阻断生效。`)) {
                              api.deleteClause(cid, c.id).then(() => { toast('条款已删除；请检查引用', 'success'); return refreshAll() }).catch((e) => toast(e.message, 'error'))
                            } }}>🗑</button>
                        </span>
                      )}
                    </div>
                    <div className="ci-id">{c.id}</div>
                    <div className="ci-badges">
                      {vars.length > 0 && <Badge tone="amber">变量×{vars.length}</Badge>}
                      {refs.length > 0 && <Badge tone="blue">引用×{refs.length}</Badge>}
                      {dangling && <Badge tone="red">悬空引用</Badge>}
                    </div>
                  </div>
                )
              })}
              {detail.clauses.length === 0 && <div className="muted" style={{ padding: 10, fontSize: 12.5 }}>暂无条款，请在中间编辑器新增。</div>}
            </div>
            {canEdit && <AddClauseBox cid={cid} afterId={selectedId} onDone={refreshAll} />}
          </div>
        </aside>

        {/* 中：条款编辑器 */}
        <section className="editor-center">
          <div className="card card-pad">
            {selected && doc ? (
              <ClauseEditor key={selected.id} cid={cid} clause={selected} no={selectedNo} doc={doc}
                canEdit={!!canEdit} onSaved={refreshAll}
                onSend={() => setSendOpen(true)}
                approvedCurrent={approvedCurrent} blockingCount={blocking.length} />
            ) : (
              <Empty text="选择左侧条款进行编辑，或新增第一条条款" />
            )}
          </div>
          <div className="card card-pad mt-14">
            <div className="card-title">完整稿实时渲染（标记已解析为当前显示序号与变量值）</div>
            {doc && <DocumentView doc={doc} />}
          </div>
        </section>

        {/* 右：变量 / 引用 / 法务 / 记录 */}
        <aside className="editor-col">
          <div className="card card-pad">
            <Tabs active={rightTab} onChange={(k) => setRightTab(k as RightTab)} tabs={[
              { key: 'vars', label: `变量 ${detail.variables.length}` },
              { key: 'refs', label: '引用与校验', badge: blocking.length || undefined, tone: 'red' },
              { key: 'notes', label: `法务私域 ${detail.notes.length}` },
              { key: 'records', label: `交换记录 ${(detail.outbound_packages?.length ?? 0) + detail.inbound_packages.length}` },
            ]} />
            {rightTab === 'vars' && <VariablesPanel cid={cid} detail={detail} canEdit={!!canEdit} onChanged={refreshAll} onJump={(id) => setSelectedId(id)} />}
            {rightTab === 'refs' && <RefsPanel validation={validation} onJump={(id) => setSelectedId(id)} />}
            {rightTab === 'notes' && <NotesPanel cid={cid} detail={detail} accountRole={account?.role ?? ''} onChanged={refreshAll} goReview={() => nav(`/contract/${cid}/review`)} />}
            {rightTab === 'records' && <RecordsPanel cid={cid} detail={detail} canEdit={!!canEdit} onChanged={refreshAll} goInbox={() => nav(`/contract/${cid}/inbox`)} goCompare={(pid) => nav(`/contract/${cid}/compare?pkg=${pid}`)} />}
          </div>
        </aside>
      </div>

      <Modal open={diffOpen} wide onClose={() => setDiffOpen(false)} title="工作稿 vs 最近基线：实际内容差异与受影响引用">
        {diffLoading && <Spinner label="计算差异…" />}
        {diffData && <DiffReportView report={diffData} onJumpClause={(id) => { setSelectedId(id); setDiffOpen(false); setRightTab('refs') }} />}
      </Modal>

      <SendModal open={sendOpen} onClose={() => setSendOpen(false)} cid={cid} revision={detail.contract.work_revision}
        inboxBaselineOk={inboxBaselineOk} canSend={!!canEdit} onDone={async () => { await refreshAll(); setSendOpen(false); toast('正式文书已生成并进入对方收件模拟端', 'success') }} />

      <ConfirmDialog open={exitOpen} title="退出本次协商？" danger confirmText="确认退出" busy={busy}
        message={<div>退出后合同状态变为「已退出/终止」，所有文书与协商事实保留只读，不能再发送或接受。<br /><br />
          <textarea value={exitReason} onChange={(e) => setExitReason(e.target.value)} rows={2} /></div>}
        onConfirm={doExit} onCancel={() => setExitOpen(false)} />
    </div>
  )
}

/* ---------------- 条款编辑器 ---------------- */
function ClauseEditor({ cid, clause, no, doc, canEdit, onSaved, onSend, approvedCurrent, blockingCount }: {
  cid: string; clause: any; no: number; doc: any; canEdit: boolean
  onSaved: () => Promise<void> | void; onSend: () => void; approvedCurrent: boolean; blockingCount: number
}) {
  const [title, setTitle] = useState(clause.title)
  const [text, setText] = useState(clause.text)
  const [saving, setSaving] = useState(false)
  const taRef = useRef<HTMLTextAreaElement>(null)
  const dirty = title !== clause.title || text !== clause.text

  useEffect(() => { setTitle(clause.title); setText(clause.text) }, [clause.id, clause.title, clause.text])

  function insertMarker(marker: string) {
    const ta = taRef.current
    const start = ta?.selectionStart ?? text.length
    const end = ta?.selectionEnd ?? text.length
    const next = text.slice(0, start) + marker + text.slice(end)
    setText(next)
    requestAnimationFrame(() => { ta?.focus(); const pos = start + marker.length; ta?.setSelectionRange(pos, pos) })
  }

  async function save() {
    setSaving(true)
    try {
      await api.updateClause(cid, clause.id, { title, text })
      toast('条款已保存（稳定 id 不变）', 'success')
      await onSaved()
    } catch (e: any) { toast(e.message, 'error') } finally { setSaving(false) }
  }

  const tokens = renderTokens(text, doc)

  return (
    <div>
      <div className="flex gap-8 center wrap" style={{ marginBottom: 10 }}>
        <Badge tone="blue">当前显示：第 {no} 条</Badge>
        <code className="mono dim">稳定身份：{clause.id}</code>
        {dirty && <Badge tone="amber">有未保存修改</Badge>}
      </div>
      <Field label="条款标题">
        <input value={title} disabled={!canEdit} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label="条款文字（用工具栏插入具名变量 ⟦v:key⟧ 与显式条款引用 ⟦r:id⟧；编号不写死，由顺序推导）">
        <textarea ref={taRef} rows={9} value={text} disabled={!canEdit} onChange={(e) => setText(e.target.value)}
          style={{ fontFamily: 'var(--mono)', fontSize: 13 }} />
      </Field>
      {canEdit && (
        <div className="editor-toolbar">
          <span className="muted" style={{ fontSize: 12.5 }}>插入变量：</span>
          <select className="marker-select" value="" onChange={(e) => { if (e.target.value) insertMarker(`⟦v:${e.target.value}⟧`); e.target.value = '' }}>
            <option value="">选择变量…</option>
            {doc.variables.map((v: any) => <option key={v.key} value={v.key}>{v.label}（{v.key} = {v.value}{v.unit}）</option>)}
          </select>
          <span className="muted" style={{ fontSize: 12.5 }}>插入引用：</span>
          <select className="marker-select" value="" onChange={(e) => { if (e.target.value) insertMarker(`⟦r:${e.target.value}⟧`); e.target.value = '' }}>
            <option value="">选择条款（按稳定 id）…</option>
            {doc.clauses.map((c: any, i: number) => <option key={c.id} value={c.id}>第{i + 1}条《{c.title}》({c.id})</option>)}
          </select>
          <Button size="sm" variant="secondary" onClick={save} disabled={!dirty || saving}>{saving ? '保存中…' : '保存条款'}</Button>
        </div>
      )}
      <div className="preview-box">
        <h5>本条款渲染预览（标记即时解析）</h5>
        <div className="preview-text">
          {tokens.map((t, i) => (
            <span key={i} className={t.kind === 'var' ? 'tok-var' : t.kind === 'ref' ? 'tok-ref' : t.kind === 'unknown' ? 'tok-unknown' : ''}
              title={t.key ? `变量 ${t.key}` : t.target ? `引用 ${t.target}` : undefined}>{t.text}</span>
          ))}
        </div>
        <div className="marker-legend">
          <span><span className="tok-var">变量</span> 金额/期限只有一个值与单位，所有使用位置可追溯</span>
          <span><span className="tok-ref">条款引用</span> 渲染序号随当前顺序变化，身份始终是稳定 id</span>
          <span><span className="tok-unknown">未解析</span> 会在引用与校验面板报阻断</span>
        </div>
      </div>
      {canEdit && (
        <div className="flex gap-8 mt-12 between center wrap">
          <span className="muted" style={{ fontSize: 12.5 }}>
            发送闸门：完整性{blockingCount === 0 ? '通过' : `有 ${blockingCount} 项阻断`}；业务批准{approvedCurrent ? '已匹配当前稿' : '未匹配（需重新提交审核并批准）'}
          </span>
          <Button variant="primary" onClick={onSend} disabled={blockingCount > 0}>发送正式稿（整稿/变更包）</Button>
        </div>
      )}
    </div>
  )
}

/* ---------------- 新增条款 ---------------- */
function AddClauseBox({ cid, afterId, onDone }: { cid: string; afterId: string | null; onDone: () => Promise<void> | void }) {
  const [open, setOpen] = useState(false)
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [insertAfter, setInsertAfter] = useState(true)
  const [busy, setBusy] = useState(false)
  async function add() {
    if (!title.trim()) { toast('请填写条款标题', 'error'); return }
    setBusy(true)
    try {
      await api.addClause(cid, { title: title.trim(), text, ...(insertAfter && afterId ? { after_id: afterId } : {}) })
      toast('新条款已插入；旧条款稳定身份与引用不变', 'success')
      setTitle(''); setText(''); setOpen(false); await onDone()
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(false) }
  }
  if (!open) return <Button size="sm" variant="secondary" className="mt-12" style={{ width: '100%' }} onClick={() => setOpen(true)}>＋ 新增条款（稳定 id）</Button>
  return (
    <div className="mt-12" style={{ border: '1px solid var(--line)', borderRadius: 9, padding: 10, background: '#fbfcfe' }}>
      <Field label="新条款标题"><input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="例如：绿色施工与环保" /></Field>
      <Field label="正文（可稍后编辑并插入标记）"><textarea rows={4} value={text} onChange={(e) => setText(e.target.value)} /></Field>
      <label className="checkbox-row"><input type="checkbox" checked={insertAfter} onChange={(e) => setInsertAfter(e.target.checked)} /> 插入到当前选中条款之后（否则追加到末尾）</label>
      <div className="flex gap-8 mt-8">
        <Button size="sm" onClick={add} disabled={busy}>{busy ? '添加中…' : '添加'}</Button>
        <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>取消</Button>
      </div>
    </div>
  )
}

/* ---------------- 变量面板 ---------------- */
function VariablesPanel({ cid, detail, canEdit, onChanged, onJump }: {
  cid: string; detail: ContractDetailInternal; canEdit: boolean; onChanged: () => Promise<void> | void; onJump: (id: string) => void
}) {
  const [editingKey, setEditingKey] = useState<string | null>(null)
  const [form, setForm] = useState<any>(null)
  const usageMap = useMemo(() => {
    const m: Record<string, any[]> = {}
    // 从 clauses 文本直接解析使用位置
    for (const c of detail.clauses) for (const k of extractVarKeys(c.text)) (m[k] ||= []).push(c)
    return m
  }, [detail.clauses])

  function startNew() { setEditingKey('__new__'); setForm({ key: '', label: '', kind: 'text', value: '', unit: '', source_clause_id: '' }) }
  function startEdit(v: any) { setEditingKey(v.key); setForm({ ...v }) }
  async function save() {
    try {
      await api.upsertVariable(cid, form)
      toast('变量已保存；所有使用位置的渲染值同步更新', 'success')
      setEditingKey(null); await onChanged()
    } catch (e: any) { toast(e.message, 'error') }
  }
  async function remove(v: any) {
    if (!confirm(`删除变量 ${v.key}？若条款正文仍有 ⟦v:${v.key}⟧，校验将报缺失变量并阻断发送。`)) return
    try { await api.deleteVariable(v.id); toast('变量已删除', 'success'); await onChanged() } catch (e: any) { toast(e.message, 'error') }
  }

  return (
    <div>
      <div className="flex between center" style={{ marginBottom: 10 }}>
        <span className="muted" style={{ fontSize: 12.5 }}>金额/期限变量只有一个明确值与单位；使用位置由标记解析。</span>
        {canEdit && <Button size="sm" onClick={startNew}>＋ 变量</Button>}
      </div>
      <div className="flex flex-col gap-8">
        {detail.variables.map((v) => (
          <div key={v.id} className="variable-row">
            <div className="var-head">
              <code className="mono">{v.key}</code>
              <Badge tone={v.kind === 'amount' ? 'green' : v.kind === 'term' ? 'amber' : v.kind === 'date' ? 'cyan' : 'gray'}>
                {({ amount: '金额', term: '期限', date: '日期', ratio: '比例', text: '文本' } as any)[v.kind] || v.kind}
              </Badge>
              <span className="var-value">{v.value}<span className="muted" style={{ fontWeight: 400 }}> {v.unit}</span></span>
              <span className="muted" style={{ fontSize: 12 }}>{v.label}</span>
              {canEdit && <span style={{ marginLeft: 'auto' }} className="flex gap-6">
                <button className="btn-link" onClick={() => startEdit(v)}>编辑</button>
                <button className="btn-link danger" onClick={() => remove(v)}>删除</button>
              </span>}
            </div>
            <div className="usage-chips">
              {(usageMap[v.key] || []).length === 0 && <span className="muted" style={{ fontSize: 12 }}>当前正文未使用</span>}
              {(usageMap[v.key] || []).map((c: any) => (
                <Badge key={c.id} tone="cyan" >使用于 第{detail.clauses.findIndex((x) => x.id === c.id) + 1}条《{c.title}》</Badge>
              ))}
              {v.source_clause_id && <Badge tone="purple">定义来源：{detail.clauses.find((c) => c.id === v.source_clause_id)?.title || v.source_clause_id}</Badge>}
            </div>
            {editingKey === v.key && <VariableForm form={form} setForm={setForm} clauses={detail.clauses} onSave={save} onCancel={() => setEditingKey(null)} />}
          </div>
        ))}
        {editingKey === '__new__' && <div className="variable-row"><VariableForm form={form} setForm={setForm} clauses={detail.clauses} onSave={save} onCancel={() => setEditingKey(null)} /></div>}
      </div>
    </div>
  )
}

function VariableForm({ form, setForm, clauses, onSave, onCancel }: { form: any; setForm: (f: any) => void; clauses: any[]; onSave: () => void; onCancel: () => void }) {
  return (
    <div style={{ borderTop: '1px dashed var(--line)', paddingTop: 10, marginTop: 4 }}>
      <div className="grid grid-2" style={{ gap: 8 }}>
        <Field label="key（标记名，英文；保存后作为稳定身份不可改）"><input value={form.key} disabled={!!form.id}
          onChange={(e) => setForm({ ...form, key: e.target.value })} placeholder="如 breach_term" /></Field>
        <Field label="中文名称"><input value={form.label || ''} onChange={(e) => setForm({ ...form, label: e.target.value })} /></Field>
        <Field label="类型">
          <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            <option value="text">文本</option><option value="amount">金额</option><option value="term">期限</option>
            <option value="date">日期</option><option value="ratio">比例</option>
          </select>
        </Field>
        <Field label="明确值"><input value={form.value ?? ''} onChange={(e) => setForm({ ...form, value: e.target.value })} /></Field>
        <Field label="单位（金额/期限必填）"><input value={form.unit ?? ''} onChange={(e) => setForm({ ...form, unit: e.target.value })} placeholder="元 / 日 / …" /></Field>
        <Field label="定义来源条款（可选）">
          <select value={form.source_clause_id || ''} onChange={(e) => setForm({ ...form, source_clause_id: e.target.value })}>
            <option value="">— 无 —</option>
            {clauses.map((c, i) => <option key={c.id} value={c.id}>第{i + 1}条 {c.title}</option>)}
          </select>
        </Field>
      </div>
      <div className="flex gap-8"><Button size="sm" onClick={onSave}>保存变量</Button><Button size="sm" variant="ghost" onClick={onCancel}>取消</Button></div>
    </div>
  )
}

/* ---------------- 引用与校验面板 ---------------- */
function RefsPanel({ validation, onJump }: { validation: any; onJump: (id: string) => void }) {
  if (!validation) return <Spinner label="校验中…" />
  const edges: { source_id: string; target_id: string }[] = validation.edges || []
  return (
    <div>
      <div className="flex gap-8 wrap" style={{ marginBottom: 10 }}>
        <Badge tone={validation.valid ? 'green' : 'red'}>{validation.valid ? '校验通过，可发送' : '存在阻断/警告'}</Badge>
        <Badge tone="blue">引用边 {edges.length}</Badge>
        <Badge tone="gray">正文总字 {validation.clause_text_chars}</Badge>
      </div>
      {(validation.problems || []).length > 0 && (
        <div className="problem-panel" style={{ marginBottom: 12 }}>
          <div className="problem-panel-title">校验问题（删除被引用定义必须解决引用或阻本稿生效）</div>
          <ul className="problem-list">
            {validation.problems.map((p: Problem, i: number) => (
              <li key={i} className={p.severity === 'error' ? 'problem-error' : 'problem-warning'}>
                <Badge tone={p.severity === 'error' ? 'red' : 'amber'}>{p.code}</Badge><span>{p.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="card-title" style={{ fontSize: 13.5 }}>显式条款引用（点击来源条款跳转）</div>
      <div className="ref-list">
        {edges.length === 0 && <div className="muted" style={{ fontSize: 12.5 }}>暂无 ⟦r:id⟧ 引用。</div>}
        {edges.map((e, i) => {
          const src = validation.rendered_clauses?.find((r: any) => r.id === e.source_id)
          const tgt = validation.rendered_clauses?.find((r: any) => r.id === e.target_id)
          const dangling = !tgt
          return (
            <div key={i} className={cn('ref-card', dangling && 'ref-danger')} style={{ padding: '8px 10px' }}>
              <div className="ref-flow">
                <button className="btn-link" onClick={() => onJump(e.source_id)}>第{src?.no ?? '?'}条《{src?.title || e.source_id}》</button>
                <span className="ref-arrow">⟦r⟧→</span>
                {dangling
                  ? <Badge tone="red">悬空：{e.target_id} 不存在</Badge>
                  : <Badge tone="blue">第{tgt.no}条《{tgt.title}》</Badge>}
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

/* ---------------- 法务私域面板 ---------------- */
function NotesPanel({ cid, detail, accountRole, onChanged, goReview }: {
  cid: string; detail: ContractDetailInternal; accountRole: string; onChanged: () => Promise<void> | void; goReview: () => void
}) {
  const [content, setContent] = useState('')
  const [suggestion, setSuggestion] = useState('')
  const [risk, setRisk] = useState('high')
  const [clauseId, setClauseId] = useState('')
  const [busy, setBusy] = useState(false)
  const isLegal = accountRole === 'legal'
  async function add() {
    if (!content.trim()) { toast('备注内容不能为空', 'error'); return }
    setBusy(true)
    try {
      await api.addNote(cid, { content, suggestion, risk_level: risk, clause_id: clauseId || null, category: '法务风险与修改意见' })
      toast('法务备注已保存（仅内部可见，不会进入任何外部文书包）', 'success')
      setContent(''); setSuggestion(''); await onChanged()
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <div>
      <div className="private-banner">🔒 法务私域：以下备注与修改意见只对我方经办/法务/批准人可见；对方接口、整稿/变更包载荷与快照均不包含这些内容。</div>
      {detail.notes.map((n) => (
        <div key={n.id} className={cn('note-card', `risk-${n.risk_level}`)} style={{ marginBottom: 10 }}>
          <div className="note-head">
            <Badge tone={n.risk_level === 'high' ? 'red' : n.risk_level === 'medium' ? 'amber' : 'cyan'}>
              {({ high: '高风险', medium: '中风险', low: '低风险' } as any)[n.risk_level] || n.risk_level}
            </Badge>
            <b style={{ fontSize: 13 }}>{n.author_name}</b>
            <span className="muted" style={{ fontSize: 11.5 }}>{fmtTime(n.created_at)}</span>
            {n.clause_id && <Badge tone="gray">关联 {detail.clauses.find((c) => c.id === n.clause_id)?.title || n.clause_id}</Badge>}
            <Badge tone={n.status === 'open' ? 'amber' : 'green'}>{n.status === 'open' ? '待处理' : n.status}</Badge>
          </div>
          <div className="note-body">{n.content}</div>
          {n.suggestion && <div className="note-suggest">修改意见：{n.suggestion}</div>}
        </div>
      ))}
      {!isLegal && <Button variant="secondary" style={{ width: '100%' }} onClick={goReview}>前往内部审核页查看审核流程</Button>}
      {isLegal && (
        <div style={{ borderTop: '1px solid var(--line)', paddingTop: 12 }}>
          <div className="card-title" style={{ fontSize: 13.5 }}>记录新的内部风险 / 修改意见</div>
          <Field label="关联条款（可选）">
            <select value={clauseId} onChange={(e) => setClauseId(e.target.value)}>
              <option value="">通用风险（不关联具体条款）</option>
              {detail.clauses.map((c, i) => <option key={c.id} value={c.id}>第{i + 1}条 {c.title}</option>)}
            </select>
          </Field>
          <Field label="风险等级">
            <select value={risk} onChange={(e) => setRisk(e.target.value)}><option value="high">高</option><option value="medium">中</option><option value="low">低</option></select>
          </Field>
          <Field label="内部风险记录（不会外发）"><textarea rows={4} value={content} onChange={(e) => setContent(e.target.value)} /></Field>
          <Field label="修改意见 / 建议"><textarea rows={2} value={suggestion} onChange={(e) => setSuggestion(e.target.value)} /></Field>
          <Button onClick={add} disabled={busy}>{busy ? '保存中…' : '保存法务备注'}</Button>
        </div>
      )}
    </div>
  )
}

/* ---------------- 交换记录面板 ---------------- */
function RecordsPanel({ cid, detail, canEdit, onChanged, goInbox, goCompare }: {
  cid: string; detail: ContractDetailInternal; canEdit: boolean; onChanged: () => Promise<void> | void; goInbox: () => void; goCompare: (pid: string) => void
}) {
  const [busyPid, setBusyPid] = useState<string | null>(null)
  const all = [
    ...(detail.outbound_packages ?? []).map((p) => ({ ...p, _dir: 'out' as const })),
    ...detail.inbound_packages.map((p) => ({ ...p, _dir: 'in' as const })),
  ].sort((a, b) => (a.created_at < b.created_at ? 1 : -1))
  async function withdraw(pid: string) {
    if (!confirm('撤回该正式提案？已发送事实与对方已回应保留，对方将不能再应用/接受该包。')) return
    setBusyPid(pid)
    try { await api.withdraw(cid, pid); toast('提案已撤回，历史事实保留', 'success'); await onChanged() }
    catch (e: any) { toast(e.message, 'error') } finally { setBusyPid(null) }
  }
  const statusTone: any = { sent: 'blue', applied: 'green', rejected: 'red', withdrawn: 'gray', apply_failed: 'red' }
  const statusLabel: any = { sent: '已发送/待处理', applied: '对方已应用', rejected: '已拒绝', withdrawn: '已撤回', apply_failed: '原子应用失败' }
  return (
    <div>
      <div className="flex gap-8" style={{ marginBottom: 10 }}>
        <Button size="sm" variant="secondary" onClick={goInbox}>打开回稿收件箱</Button>
      </div>
      {all.length === 0 && <div className="muted" style={{ fontSize: 12.5 }}>尚未发送任何正式文书。完成内部审核与批准后，在条款编辑器点击「发送正式稿」。</div>}
      {all.map((p) => (
        <div key={p.id} className="pkg-card">
          <div className="pkg-head">
            <Badge tone={p.format === 'full' ? 'purple' : 'cyan'}>{p.format === 'full' ? '整稿 FULL' : '变更包 DELTA'}</Badge>
            <Badge tone={statusTone[p.status] || 'gray'}>{statusLabel[p.status] || p.status}</Badge>
            <span className="muted" style={{ fontSize: 11.5, marginLeft: 'auto' }}>R{p.round_no} · {fmtTime(p.created_at)}</span>
          </div>
          <div className="pkg-summary">{p.summary}</div>
          <div className="pkg-stats">
            {p.payload_stats.clause_text_chars != null && <Badge tone="gray">正文 {p.payload_stats.clause_text_chars} 字</Badge>}
            {p.payload_stats.op_count != null && <Badge tone="gray">{p.payload_stats.op_count} 操作</Badge>}
            {p.payload_stats.ops_text_chars != null && <Badge tone="gray">改文 {p.payload_stats.ops_text_chars} 字</Badge>}
            {p.payload_stats.payload_chars != null && <Badge tone="gray">载荷 {p.payload_stats.payload_chars} 字符（含元数据）</Badge>}
          </div>
          <div className="flex gap-6 wrap">
            <button className="btn-link" onClick={() => goCompare(p.id)}>版本对照</button>
            <button className="btn-link" onClick={() => void downloadPackageFile(p.id)}>下载原始包</button>
            {p._dir === 'out' && canEdit && (p.status === 'sent' || p.status === 'applied') && !detail.readiness.ready && (
              <button className="btn-link danger" disabled={busyPid === p.id} onClick={() => withdraw(p.id)}>
                {busyPid === p.id ? '撤回中…' : '撤回提案'}
              </button>
            )}
          </div>
        </div>
      ))}
    </div>
  )
}

/* ---------------- 发送弹窗（格式选择 + 闸门结果） ---------------- */
function SendModal({ open, onClose, cid, revision, inboxBaselineOk, canSend, onDone }: {
  open: boolean; onClose: () => void; cid: string; revision: number; inboxBaselineOk: boolean
  canSend: boolean; onDone: () => void
}) {
  const [format, setFormat] = useState<'full' | 'delta'>('full')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<any>(null)
  const [result, setResult] = useState<any>(null)
  const nav = useNavigate()

  useEffect(() => { if (open) { setError(null); setResult(null); setBusy(false) } }, [open])

  async function send() {
    setBusy(true); setError(null)
    try {
      const r = await api.issuePackage(cid, { format, base_revision: revision, note })
      setResult(r)
      toast(`${format === 'full' ? '整稿' : '变更包'}已发送（R${r.stats.round_no}）`, 'success')
      onDone()
    } catch (e: any) {
      setError(e)
    } finally { setBusy(false) }
  }

  return (
    <Modal open={open} onClose={onClose} title="出具正式协商稿并发往对方收件模拟端" wide={false}
      footer={result ? <>
        <Button variant="secondary" onClick={() => nav(`/contract/${cid}/compare`)}>查看对照</Button>
        <Button onClick={onClose}>完成</Button>
      </> : <>
        <Button variant="ghost" onClick={onClose}>取消</Button>
        <Button onClick={send} disabled={busy || !canSend || (format === 'delta' && !inboxBaselineOk)}>{busy ? '生成并发送中…' : '确认发送'}</Button>
      </>}>
      {result ? (
        <div>
          <div className="readiness-banner readiness-ready" style={{ marginBottom: 12 }}>
            <div className="readiness-icon">✓</div>
            <div><b>正式包已生成并写入交换事实</b><div className="muted" style={{ fontSize: 12.5 }}>包 ID：{result.package.id}</div></div>
          </div>
          <div className="kv-grid">
            <dt>规范</dt><dd>{result.package.format === 'full' ? '整稿（自足全文）' : '变更包（稳定条款增删改 + 基线）'}</dd>
            <dt>轮次</dt><dd>R{result.stats.round_no}</dd>
            <dt>条款正文字数</dt><dd>{result.stats.clause_text_chars ?? '—'}</dd>
            <dt>变更携带改文</dt><dd>{result.stats.ops_text_chars ?? '—'} 字</dd>
            <dt>序列化载荷</dt><dd>{result.stats.payload_chars} 字符（含操作元数据）</dd>
          </div>
          <p className="muted mt-12" style={{ fontSize: 12.5 }}>对方账号登录后将在「对方收件模拟端」看到该包；整稿可直接核验全文，变更包会校验基线哈希并原子应用。</p>
        </div>
      ) : (
        <div>
          <div className="role-grid" style={{ gridTemplateColumns: '1fr 1fr' }}>
            <button type="button" className="role-card" style={{ borderColor: format === 'full' ? 'var(--brand)' : undefined }} onClick={() => setFormat('full')}>
              <div className="rc-name">📄 整稿包 FULL</div>
              <div className="rc-org">自足携带全部条款/变量，对方无需旧文件即可核全文；每轮重复未改段落，可逐字核对是否夹带未列变化。</div>
            </button>
            <button type="button" className="role-card" disabled={!inboxBaselineOk}
              style={{ borderColor: format === 'delta' ? 'var(--brand)' : undefined, opacity: inboxBaselineOk ? 1 : .55 }}
              onClick={() => setFormat('delta')}>
              <div className="rc-name">🧩 变更包 DELTA</div>
              <div className="rc-org">只载稳定条款增删改与双方基线；传输小、议题直接。{inboxBaselineOk ? '对方基线可用。' : '对方基线缺失/已清除，不能发增量，请先发整稿补全。'}</div>
            </button>
          </div>
          <div className="field mt-12"><span className="field-label">随包说明（可选，会出现在包 note 中）</span>
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="例如：本轮仅调整逾期期限，请同时核对交付日定义" /></div>
          <div className="field-hint">
            发送闸门：① 完整性校验无悬空引用/缺失变量；② 存在与当前工作代次+内容哈希匹配的业务批准；③ 携带 base_revision={revision} 乐观锁，
            若另一会话已同时出具正式版将返回 409，需刷新后重试。
          </div>
          {error && <ErrorBox error={error} onRetry={send} />}
          {error?.code === 'APPROVAL_REQUIRED' && (
            <Button variant="secondary" size="sm" className="mt-8" onClick={() => nav(`/contract/${cid}/review`)}>前往内部审核完成法务与批准 →</Button>
          )}
          {error?.code === 'WORK_REVISION_CONFLICT' && (
            <Button variant="secondary" size="sm" className="mt-8" onClick={() => { onClose(); window.location.reload() }}>刷新页面获取最新代次</Button>
          )}
        </div>
      )}
    </Modal>
  )
}
