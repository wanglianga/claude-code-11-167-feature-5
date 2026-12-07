import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api, ApiClientError } from '../api'
import { useAuth } from '../auth'
import { toast } from '../components/Toast'
import { Badge, Button, ErrorBox, Field, Modal, Spinner } from '../components/ui'
import { DiffReportView, DocumentView } from '../components/DiffView'
import { cn, fmtTime } from '../protocol'
import { downloadPackageFile } from '../download'
import type { ContractDetail, PackageBrief } from '../types'

export default function Inbox() {
  const { cid = '' } = useParams()
  const { account } = useAuth()
  const [d, setD] = useState<ContractDetail | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const load = useCallback(async () => {
    try { setD(await api.getContract(cid) as ContractDetail); setErr(null) } catch (e: any) { setErr(e.message) }
  }, [cid])
  useEffect(() => { void load() }, [load])

  if (err) return <div className="main"><ErrorBox error={{ message: err }} onRetry={load} /></div>
  if (!d) return <div className="main"><Spinner label="加载收件箱…" /></div>

  if (d.view === 'counterparty' || account?.role === 'counterparty') {
    return <CounterInbox cid={cid} d={d as Extract<ContractDetail, { view: 'counterparty' }>} onChanged={load} />
  }
  return <InternalInbox cid={cid} d={d as Extract<ContractDetail, { view: 'internal' }>} onChanged={load} />
}

/* ======================================================================= #
 * 对方本地收件模拟端：明确理解 full / delta 两种规范
 * ======================================================================= */
function CounterInbox({ cid, d, onChanged }: { cid: string; d: Extract<ContractDetail, { view: 'counterparty' }>; onChanged: () => Promise<void> }) {
  const nav = useNavigate()
  const [expanded, setExpanded] = useState<string | null>(null)
  const [pkgDetail, setPkgDetail] = useState<Record<string, any>>({})
  const [busyPid, setBusyPid] = useState<string | null>(null)
  const [actionError, setActionError] = useState<{ pid: string; error: any } | null>(null)
  const [applyDiff, setApplyDiff] = useState<{ pid: string; diff: any } | null>(null)
  const [docModal, setDocModal] = useState<{ title: string; doc: any } | null>(null)
  const [rejectPid, setRejectPid] = useState<string | null>(null)
  const [rejectReason, setRejectReason] = useState('')
  const [replyOpen, setReplyOpen] = useState(false)
  const [replyResult, setReplyResult] = useState<any>(null)

  async function openPkg(p: PackageBrief) {
    if (expanded === p.id) { setExpanded(null); return }
    setExpanded(p.id)
    if (!pkgDetail[p.id]) {
      try {
        const r = await api.getPackage(p.id)
        setPkgDetail((m) => ({ ...m, [p.id]: r }))
      } catch (e: any) { toast(e.message, 'error') }
    }
  }

  async function applyPkg(p: PackageBrief) {
    setBusyPid(p.id); setActionError(null)
    try {
      const r = await api.applyPackage(p.id)
      toast(r.idempotent ? '该包此前已应用' : '文书已核验并原子应用到本地基线', 'success')
      if (r.diff) setApplyDiff({ pid: p.id, diff: r.diff })
      await onChanged()
    } catch (e) {
      setActionError({ pid: p.id, error: e })
    } finally { setBusyPid(null) }
  }

  async function accept() {
    setBusyPid('accept')
    try {
      const r = await api.accept(cid, {})
      toast(r.readiness?.ready ? '对方已接受；若我方也接受同稿即进入待定稿' : '已绑定当前完整可读稿记录接受', 'success')
      await onChanged()
    } catch (e: any) { toast(e.message, 'error') } finally { setBusyPid(null) }
  }

  async function doReject() {
    if (!rejectPid) return
    setBusyPid(rejectPid)
    try {
      await api.rejectPackage(rejectPid, rejectReason || '对方拒绝该正式稿')
      toast('已记录拒绝事实', 'success')
      setRejectPid(null); setRejectReason(''); await onChanged()
    } catch (e: any) { toast(e.message, 'error') } finally { setBusyPid(null) }
  }

  async function clearBaseline() {
    if (!confirm('模拟对方清空本地基线？\n清空后所有变更包将无法套用，必须由我方补送 10000 字级自足整稿后才能继续。')) return
    try { await api.clearBaseline(cid); toast('本地基线已清除（演示）', 'info'); await onChanged() } catch (e: any) { toast(e.message, 'error') }
  }
  async function requestSupplement() {
    try { await api.baselineRequest(cid); toast('已向我方发出“补送完整稿”请求（事实留痕）', 'success'); await onChanged() } catch (e: any) { toast(e.message, 'error') }
  }

  const inbox = d.inbox
  const latestAcceptedHash = d.readiness?.b?.content_hash

  return (
    <div className="main" style={{ maxWidth: 1400 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">🧑‍💼 对方本地收件模拟端 · {d.contract.title}</h1>
          <div className="page-subtitle">
            本模拟端明确理解 <Badge tone="purple">整稿 FULL</Badge> 与 <Badge tone="cyan">变更包 DELTA</Badge> 两种规范：
            整稿自足可直接核全文；变更包校验基线哈希后原子应用，多操作要么全部生效、要么保原稿列问题。
          </div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/final`)}>完整定稿预览 / 接受还原</Button>
          <Button onClick={() => setReplyOpen(true)}>✍️ 提出条款修改（回稿）</Button>
        </div>
      </div>

      <div className={cn('readiness-banner', d.readiness.ready ? 'readiness-ready' : 'readiness-pending')}>
        <div className="readiness-icon">{d.readiness.ready ? '✓' : '⏳'}</div>
        <div style={{ flex: 1 }}>
          <b>{d.readiness.ready ? '双方已接受同一哈希完整稿，进入待定稿' : '接受状态：对方' + (d.readiness.b ? '已接受 ' + d.readiness.b.content_hash.slice(0, 10) + '…' : '未接受') + '；我方' + (d.readiness.a ? '已接受' : '未接受')}</b>
          <div className="muted" style={{ fontSize: 12.5 }}>
            当前最新稿哈希：{d.readiness.hash ? d.readiness.hash.slice(0, 20) + '…' : '—'}；接受只绑定可完整读取的确定稿，查看/下载/评论不等于接受全约。
            {latestAcceptedHash && <span> 你方接受记录：{latestAcceptedHash.slice(0, 12)}…</span>}
          </div>
        </div>
        {d.readiness.ready && <Button variant="success" onClick={() => nav(`/contract/${cid}/final`)}>查看待定稿</Button>}
        <Button variant="success" disabled={busyPid === 'accept' || !inbox?.current_snapshot_id || d.contract.status === 'terminated'} onClick={accept}>
          {busyPid === 'accept' ? '处理中…' : '✅ 接受当前完整稿'}
        </Button>
      </div>

      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <div className="card card-pad">
          <div className="card-title">本地基线状态</div>
          <div className="kv-grid">
            <dt>基线</dt><dd>{inbox?.cleared ? <Badge tone="red">已清除/缺失</Badge> : inbox?.current_snapshot_id ? <Badge tone="green">已建立</Badge> : <Badge tone="gray">尚无已应用稿</Badge>}</dd>
            <dt>基线哈希</dt><dd><code className="mono" style={{ fontSize: 11.5 }}>{inbox?.baseline_hash ? inbox.baseline_hash.slice(0, 24) + '…' : '—'}</code></dd>
            <dt>更新时间</dt><dd>{fmtTime(inbox?.updated_at)}</dd>
          </div>
          <div className="flex gap-8 mt-12 wrap">
            <Button size="sm" variant="warning" onClick={clearBaseline}>模拟清除基线</Button>
            <Button size="sm" variant="secondary" onClick={requestSupplement}>请求补送整稿</Button>
          </div>
          <div className="field-hint mt-8">清除基线后，增量包会被 <code className="mono">E_BASELINE_MISSING</code> 拦截；须收到并回读核验 10000 字级完整整稿后才能继续套用变更。</div>
        </div>
        <div className="card card-pad">
          <div className="card-title">收件统计</div>
          <div className="stat-num" style={{ fontSize: 22 }}>{d.packages.length}</div>
          <div className="stat-label">收到的正式包（含已撤回/已拒绝，事实不删）</div>
          <div className="flex gap-6 wrap mt-8">
            {['sent', 'applied', 'rejected', 'withdrawn', 'apply_failed'].map((s) => (
              <Badge key={s} tone={s === 'applied' ? 'green' : s === 'withdrawn' || s === 'rejected' ? 'gray' : s === 'apply_failed' ? 'red' : 'blue'}>
                {s}: {d.packages.filter((p) => p.status === s).length}
              </Badge>
            ))}
          </div>
        </div>
        <div className="card card-pad">
          <div className="card-title">两种规范怎么处理</div>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, lineHeight: 1.9, color: 'var(--ink-2)' }}>
            <li><b>FULL 整稿</b>：校验 document_hash + 完整性后直接成为本地可读全文，可逐字核对夹带变化。</li>
            <li><b>DELTA 变更包</b>：核对 baseline.content_hash 与本地基线；按稳定 id 原子应用 add/update/delete/reorder/var_set。</li>
            <li>任一操作非法或结果哈希不符 → 全部不生效，保留原稿并列全部问题。</li>
            <li>回稿可选择任一规范生成；所有接受都绑定快照哈希，可随时还原全文。</li>
          </ul>
        </div>
      </div>

      <div className="card card-pad">
        <div className="card-title">📦 来件箱（我方 → 对方）</div>
        {d.packages.length === 0 && <Empty2 text="暂无来件" hint="我方完成起草、法务与批准并发送后，包会出现在这里" />}
        {[...d.packages].reverse().map((p) => (
          <div key={p.id} className="pkg-card" style={{ marginBottom: 14 }}>
            <div className="pkg-head">
              <Badge tone={p.format === 'full' ? 'purple' : 'cyan'}>{p.format === 'full' ? '整稿 FULL' : '变更包 DELTA'}</Badge>
              <Badge tone={({ sent: 'blue', applied: 'green', rejected: 'red', withdrawn: 'gray', apply_failed: 'red' } as any)[p.status] || 'gray'}>
                {({ sent: '待核验/应用', applied: '已应用到基线', rejected: '已拒绝', withdrawn: '已撤回', apply_failed: '原子应用失败' } as any)[p.status] || p.status}
              </Badge>
              <b style={{ fontSize: 13.5 }}>R{p.round_no}</b>
              <span className="muted" style={{ fontSize: 11.5, marginLeft: 'auto' }}>{fmtTime(p.created_at)}</span>
            </div>
            <div className="pkg-summary">{p.summary}</div>
            <div className="pkg-stats">
              {p.payload_stats.clause_text_chars != null && <Badge tone="gray">全文 {p.payload_stats.clause_text_chars} 字</Badge>}
              {p.payload_stats.op_count != null && <Badge tone="gray">{p.payload_stats.op_count} 操作</Badge>}
              {p.payload_stats.ops_text_chars != null && <Badge tone="gray">改文 {p.payload_stats.ops_text_chars} 字</Badge>}
              {p.payload_stats.payload_chars != null && <Badge tone="gray">包载荷 {p.payload_stats.payload_chars} 字符</Badge>}
              {p.baseline_hash && <Badge tone="gray">基线 {p.baseline_hash.slice(0, 10)}…</Badge>}
              {p.result_hash && <Badge tone="gray">结果 {p.result_hash.slice(0, 10)}…</Badge>}
            </div>
            <div className="flex gap-8 wrap">
              <Button size="sm" variant="secondary" onClick={() => openPkg(p)}>{expanded === p.id ? '收起包内容' : '查看包内容/回读核验'}</Button>
              {p.status === 'sent' && p.format === 'full' && <Button size="sm" variant="primary" disabled={busyPid === p.id} onClick={() => applyPkg(p)}>{busyPid === p.id ? '核验应用中…' : '核验并应用整稿'}</Button>}
              {p.status === 'sent' && p.format === 'delta' && <Button size="sm" variant="primary" disabled={busyPid === p.id} onClick={() => applyPkg(p)}>{busyPid === p.id ? '原子应用中…' : '原子应用变更包'}</Button>}
              {p.status === 'applied' && p.applied_snapshot_id && (
                <Button size="sm" variant="secondary" onClick={async () => {
                  const s = await api.snapshot(p.applied_snapshot_id!)
                  setDocModal({ title: `应用后完整稿（快照 ${s.snapshot.seq} · ${s.snapshot.content_hash.slice(0, 12)}）`, doc: s.doc })
                }}>查看应用后完整稿</Button>
              )}
              {p.status !== 'withdrawn' && p.status !== 'rejected' && <Button size="sm" variant="danger" onClick={() => { setRejectPid(p.id); setRejectReason('') }}>拒绝整稿/提案</Button>}
              <button className="btn-link" onClick={() => void downloadPackageFile(p.id)}>下载原始包</button>
            </div>
            {actionError && actionError.pid === p.id && <div className="mt-12"><ErrorBox error={actionError.error} /></div>}
            {expanded === p.id && pkgDetail[p.id] && <PackageReader detail={pkgDetail[p.id]} onViewDoc={(doc) => setDocModal({ title: `包内${pkgDetail[p.id].payload.format === 'full' ? '整稿全文' : '重建稿'}`, doc })} />}
          </div>
        ))}
      </div>

      <ReplyBuilder cid={cid} baselineSnapshotId={inbox?.current_snapshot_id ?? null} open={replyOpen} onClose={() => setReplyOpen(false)}
        onSubmitted={(r) => { setReplyResult(r); setReplyOpen(false); void onChanged() }} />

      <Modal open={!!replyResult} wide onClose={() => setReplyResult(null)} title="对方回稿已生成（原子校验通过）">
        {replyResult && <div>
          <div className="readiness-banner readiness-ready"><div className="readiness-icon">✓</div>
            <div><b>回稿包 {replyResult.package_id}</b><div className="muted" style={{ fontSize: 12.5 }}>{replyResult.summary}</div></div></div>
          <DiffReportView report={replyResult.diff} />
        </div>}
      </Modal>

      <Modal open={!!applyDiff} wide onClose={() => setApplyDiff(null)} title={`应用后实际差异与受影响引用（包 ${applyDiff?.pid.slice(0, 12)}…）`}>
        {applyDiff && <DiffReportView report={applyDiff.diff} />}
      </Modal>

      <Modal open={!!docModal} wide onClose={() => setDocModal(null)} title={docModal?.title}>
        {docModal && <DocumentView doc={docModal.doc} />}
      </Modal>

      <Modal open={!!rejectPid} onClose={() => setRejectPid(null)} title="拒绝该文书"
        footer={<><Button variant="ghost" onClick={() => setRejectPid(null)}>取消</Button>
          <Button variant="danger" onClick={doReject} disabled={busyPid === rejectPid}>{busyPid ? '提交中…' : '确认拒绝（记录事实）'}</Button></>}>
        <Field label="拒绝理由（会写入协商事实，对我方可见）"><textarea rows={4} value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} placeholder="例如：交付日定义改动未获内部授权，需重新协商" /></Field>
      </Modal>
    </div>
  )
}

function Empty2({ text, hint }: { text: string; hint?: string }) {
  return <div className="empty"><div className="empty-text">{text}</div>{hint && <div className="empty-hint">{hint}</div>}</div>
}

/* ---------------- 包内容阅读器（回读核验 + ops 表 + 全文） ---------------- */
function PackageReader({ detail, onViewDoc }: { detail: any; onViewDoc: (doc: any) => void }) {
  const p = detail.package as PackageBrief
  const payload = detail.payload
  const v = detail.verification
  return (
    <div style={{ marginTop: 12, borderTop: '1px dashed var(--line)', paddingTop: 12 }}>
      <div className="flex gap-8 wrap center" style={{ marginBottom: 8 }}>
        <Badge tone={v.ok ? 'green' : 'red'}>{v.ok ? '回读核验通过' : '回读核验失败'}</Badge>
        <span className="muted" style={{ fontSize: 12 }}>协议 {payload.spec_version} · payload 哈希 {p.payload_hash?.slice(0, 16) ?? '—'}</span>
        {payload.format === 'full' && <Button size="sm" variant="secondary" onClick={() => onViewDoc(payload.document)}>渲染包内完整合同</Button>}
      </div>
      {v.problems?.length > 0 && <div className="problem-panel"><ul className="problem-list">
        {v.problems.map((pr: any, i: number) => <li key={i} className={pr.severity === 'error' ? 'problem-error' : 'problem-warning'}><Badge tone={pr.severity === 'error' ? 'red' : 'amber'}>{pr.code}</Badge><span>{pr.message}</span></li>)}
      </ul></div>}
      {payload.format === 'delta' && (
        <>
          <div className="kv-grid" style={{ marginBottom: 8 }}>
            <dt>基线哈希</dt><dd><code className="mono" style={{ fontSize: 11.5 }}>{payload.baseline.content_hash}</code></dd>
            <dt>基线条款顺序</dt><dd>{payload.baseline.clause_count} 条：{payload.baseline.clause_ids?.join(' → ')}</dd>
            <dt>声明结果哈希</dt><dd><code className="mono" style={{ fontSize: 11.5 }}>{payload.result_hash}</code></dd>
            {v.reconstructed_hash && <><dt>回读重建哈希</dt><dd><code className="mono" style={{ fontSize: 11.5 }}>{v.reconstructed_hash}</code></dd></>}
          </div>
          <table className="ops-table">
            <thead><tr><th>#</th><th>操作</th><th>稳定目标</th><th>内容摘要</th></tr></thead>
            <tbody>
              {payload.ops.map((op: any, i: number) => (
                <tr key={i}>
                  <td>{i + 1}</td>
                  <td><Badge tone={op.op === 'delete' ? 'red' : op.op === 'add' ? 'green' : op.op === 'reorder' ? 'blue' : 'amber'}>{op.op}</Badge></td>
                  <td><code className="mono">{op.clause_id || op.clause?.id || op.key || ''}</code></td>
                  <td>{op.clause ? `${op.clause.title}｜${(op.clause.text || '').slice(0, 60)}` : op.text ? op.text.slice(0, 80) : op.ordered_ids ? op.ordered_ids.join(' → ') : op.value ? `value=${op.value}${op.unit || ''}` : JSON.stringify(op).slice(0, 100)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {payload.format === 'full' && (
        <div className="muted" style={{ fontSize: 12.5 }}>整稿自足：{payload.clause_count} 条、正文 {payload.clause_text_chars} 字、document_hash <code className="mono">{payload.document_hash?.slice(0, 20)}…</code>。</div>
      )}
    </div>
  )
}

/* ---------------- 对方回稿操作构建器 ---------------- */
function ReplyBuilder({ cid, baselineSnapshotId, open, onClose, onSubmitted }: {
  cid: string; baselineSnapshotId: string | null; open: boolean; onClose: () => void
  onSubmitted: (r: any) => void
}) {
  const [baseline, setBaseline] = useState<any>(null)
  const [baseHash, setBaseHash] = useState<string>('')
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [ops, setOps] = useState<any[]>([])
  const [format, setFormat] = useState<'delta' | 'full'>('delta')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<any>(null)
  // 编辑表单
  const [editId, setEditId] = useState('')
  const [editTitle, setEditTitle] = useState('')
  const [EditText, setEditText] = useState('')
  const [newId, setNewId] = useState('')
  const [newTitle, setNewTitle] = useState('')
  const [newText, setNewText] = useState('')
  const [delId, setDelId] = useState('')
  const [varKey, setVarKey] = useState('')
  const [varValue, setVarValue] = useState('')
  const [varUnit, setVarUnit] = useState('')

  useEffect(() => {
    if (open) { setBaseline(null); setBaseHash(''); setOps([]); setError(null); setLoadErr(null); setNote('') }
  }, [open])

  useEffect(() => {
    if (open && baselineSnapshotId && !baseline) {
      api.snapshot(baselineSnapshotId).then((s) => { setBaseline(s.doc); setBaseHash(s.snapshot.content_hash) }).catch((e) => setLoadErr(e.message))
    }
    if (open && !baselineSnapshotId) setLoadErr('对方端尚无已应用的完整基线稿，请先应用来件。')
  }, [open, baselineSnapshotId, baseline])

  const clauseIds = baseline?.clauses?.map((c: any) => c.id) ?? []
  const varKeys = baseline?.variables?.map((v: any) => v.key) ?? []

  function addUpdate() {
    if (!editId || !EditText.trim()) { toast('请选择条款并填写新正文', 'error'); return }
    setOps((o) => [...o, { op: 'update', clause_id: editId, ...(editTitle ? { title: editTitle } : {}), text: EditText }])
    toast('已加入 update 操作', 'info')
  }
  function addAdd() {
    const id = newId.trim() || `b_${Math.random().toString(36).slice(2, 9)}`
    if (!newTitle.trim() || !newText.trim()) { toast('新条款标题与正文必填', 'error'); return }
    setOps((o) => [...o, { op: 'add', at_index: baseline?.clauses?.length ?? 0, clause: { id, title: newTitle, text: newText } }])
    setNewId(''); setNewTitle(''); setNewText(''); toast(`已加入 add 操作（稳定 id ${id}）`, 'info')
  }
  function addDelete() {
    if (!delId) return
    setOps((o) => [...o, { op: 'delete', clause_id: delId }]); setDelId(''); toast('已加入 delete 操作（注意悬空引用）', 'info')
  }
  function addVar() {
    if (!varKey || varValue === '') { toast('请选择变量并填写新值', 'error'); return }
    const v = baseline.variables.find((x: any) => x.key === varKey)
    setOps((o) => [...o, { op: 'var_set', key: varKey, value: varValue, ...(varUnit || v?.unit ? { unit: varUnit || v.unit } : {}) }])
    setVarValue(''); setVarUnit(''); toast('已加入 var_set 操作', 'info')
  }

  async function submit() {
    if (ops.length === 0) { toast('请至少添加一个操作', 'error'); return }
    setBusy(true); setError(null)
    try {
      const r = await api.counterReply(cid, { format, ops, note })
      setOps([]); setNote(''); setError(null)
      onSubmitted(r)
    } catch (e) { setError(e as ApiClientError) } finally { setBusy(false) }
  }

  return (
    <Modal open={open} wide onClose={onClose} title="对方回稿操作构建器（基于本地基线，按稳定条款 id）"
      footer={<><Button variant="ghost" onClick={onClose}>关闭</Button>
        <Button onClick={submit} disabled={busy || ops.length === 0}>{busy ? '原子校验并生成回稿…' : `生成${format === 'full' ? '整稿' : '变更包'}回稿（${ops.length} 操作）`}</Button></>}>
      {loadErr && <ErrorBox error={{ message: loadErr }} />}
      {!baseline && !loadErr && <Spinner label="读取本地基线完整稿…" />}
      {baseline && (
        <>
          <div className="flex gap-8 wrap center" style={{ marginBottom: 12 }}>
            <span className="muted" style={{ fontSize: 12.5 }}>基线：{baseline.clauses.length} 条 / {baseline.variables.length} 变量，哈希 <code className="mono">{baseHash.slice(0, 20)}…</code></span>
            <div className="flex gap-6" style={{ marginLeft: 'auto' }}>
              <Button size="sm" variant={format === 'delta' ? 'primary' : 'secondary'} onClick={() => setFormat('delta')}>回稿用变更包</Button>
              <Button size="sm" variant={format === 'full' ? 'primary' : 'secondary'} onClick={() => setFormat('full')}>回稿用整稿包</Button>
            </div>
          </div>

          <div className="grid grid-2" style={{ gap: 14 }}>
            <div className="card card-pad" style={{ boxShadow: 'none' }}>
              <div className="card-title" style={{ fontSize: 14 }}>① 修改既有条款</div>
              <Field label="稳定条款（不按当前第几套）">
                <select value={editId} onChange={(e) => {
                  setEditId(e.target.value)
                  const c = baseline.clauses.find((x: any) => x.id === e.target.value)
                  setEditTitle(c?.title || ''); setEditText(c?.text || '')
                }}>
                  <option value="">选择条款…</option>
                  {baseline.clauses.map((c: any, i: number) => <option key={c.id} value={c.id}>第{i + 1}条《{c.title}》({c.id})</option>)}
                </select>
              </Field>
              <Field label="标题（不改可留原值）"><input value={editTitle} onChange={(e) => setEditTitle(e.target.value)} /></Field>
              <Field label="新正文（可继续使用 ⟦v:⟧/⟦r:⟧ 标记）"><textarea rows={5} value={EditText} onChange={(e) => setEditText(e.target.value)} /></Field>
              <Button size="sm" onClick={addUpdate}>加入 update</Button>

              <div className="card-title mt-16" style={{ fontSize: 14 }}>② 新增条款</div>
              <Field label="稳定 id（留空自动生成）"><input value={newId} onChange={(e) => setNewId(e.target.value)} placeholder="如 b_new_env" /></Field>
              <Field label="标题"><input value={newTitle} onChange={(e) => setNewTitle(e.target.value)} /></Field>
              <Field label="正文"><textarea rows={3} value={newText} onChange={(e) => setNewText(e.target.value)} /></Field>
              <Button size="sm" onClick={addAdd}>加入 add</Button>
            </div>

            <div className="card card-pad" style={{ boxShadow: 'none' }}>
              <div className="card-title" style={{ fontSize: 14 }}>③ 删除条款 / 改变量</div>
              <Field label="删除稳定条款（若被引用会原子失败）">
                <div className="flex gap-8">
                  <select value={delId} onChange={(e) => setDelId(e.target.value)}>
                    <option value="">选择…</option>
                    {clauseIds.map((id: string) => <option key={id} value={id}>{id}</option>)}
                  </select>
                  <Button size="sm" variant="danger" onClick={addDelete}>加入 delete</Button>
                </div>
              </Field>
              <Field label="变量（金额/期限单值）">
                <select value={varKey} onChange={(e) => setVarKey(e.target.value)}>
                  <option value="">选择变量…</option>
                  {baseline.variables.map((v: any) => <option key={v.key} value={v.key}>{v.label}（{v.key}={v.value}{v.unit}）</option>)}
                </select>
              </Field>
              <div className="grid grid-2" style={{ gap: 8 }}>
                <Field label="新值"><input value={varValue} onChange={(e) => setVarValue(e.target.value)} /></Field>
                <Field label="新单位（可选）"><input value={varUnit} onChange={(e) => setVarUnit(e.target.value)} placeholder="留空沿用" /></Field>
              </div>
              <Button size="sm" onClick={addVar}>加入 var_set</Button>

              <Field label="随稿说明" >
                <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="例如：接受大部分条款，仅调整违约期限" />
              </Field>
            </div>
          </div>

          <div className="card card-pad mt-12" style={{ boxShadow: 'none' }}>
            <div className="card-title" style={{ fontSize: 14 }}>待提交操作队列（{ops.length}）——服务端将做原子校验，任一非法则整包拒绝、原稿保留</div>
            {ops.length === 0 ? <div className="muted" style={{ fontSize: 12.5 }}>队列为空。</div> : (
              <table className="ops-table">
                <thead><tr><th>#</th><th>op</th><th>目标</th><th>内容</th><th></th></tr></thead>
                <tbody>
                  {ops.map((op, i) => (
                    <tr key={i}>
                      <td>{i + 1}</td><td><Badge tone="amber">{op.op}</Badge></td>
                      <td><code className="mono">{op.clause_id || op.clause?.id || op.key}</code></td>
                      <td style={{ maxWidth: 420 }}>{(op.text || op.clause?.text || (op.value ? `value=${op.value}${op.unit || ''}` : '')).slice(0, 120)}</td>
                      <td><button className="btn-link danger" onClick={() => setOps((o) => o.filter((_, j) => j !== i))}>移除</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {error && <div className="mt-12"><ErrorBox error={error} /></div>}
          </div>
        </>
      )}
    </Modal>
  )
}

/* ======================================================================= #
 * 我方回稿收件：对照 / 采纳（替换或稳定合并）/ 拒绝
 * ======================================================================= */
function InternalInbox({ cid, d, onChanged }: { cid: string; d: any; onChanged: () => Promise<void> }) {
  const nav = useNavigate()
  const [search] = useSearchParams()
  const [detail, setDetail] = useState<Record<string, any>>({})
  const [expanded, setExpanded] = useState<string | null>(search.get('pkg'))
  const [busyPid, setBusyPid] = useState<string | null>(null)
  const [mergeError, setMergeError] = useState<any>(null)
  const [rejectPid, setRejectPid] = useState<string | null>(null)
  const [reason, setReason] = useState('')
  const [docModal, setDocModal] = useState<{ title: string; doc: any } | null>(null)
  const inbound: PackageBrief[] = d.inbound_packages || []

  useEffect(() => {
    const pid = search.get('pkg')
    if (pid && !detail[pid]) api.getPackage(pid).then((r) => setDetail((m) => ({ ...m, [pid]: r }))).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search])

  async function toggle(p: PackageBrief) {
    if (expanded === p.id) { setExpanded(null); return }
    setExpanded(p.id)
    if (!detail[p.id]) {
      const r = await api.getPackage(p.id)
      setDetail((m) => ({ ...m, [p.id]: r }))
    }
  }

  async function adopt(p: PackageBrief, mode: 'replace' | 'merge_stable') {
    const msg = mode === 'replace'
      ? '整份替换我方工作稿为对方回稿全文？未在回稿中的我方新增条款将被覆盖（请优先使用“稳定合并”）。'
      : '按稳定条款 id 以共同祖先做三方合并：对方改动的条款被采纳，我方插入/改动保留；双方同改将报冲突。'
    if (!confirm(msg)) return
    setBusyPid(p.id); setMergeError(null)
    try {
      const r = await api.adoptReply(p.id, mode)
      toast(mode === 'merge_stable'
        ? `稳定合并完成：采纳 ${r.merge?.applied_incoming?.length ?? 0} 条，保留我方 ${r.merge?.kept_current?.length ?? 0} 条`
        : '已用对方回稿替换工作稿，请重新走审核批准', 'success')
      await onChanged()
      nav(`/contract/${cid}/edit`)
    } catch (e) { setMergeError({ pid: p.id, error: e }) } finally { setBusyPid(null) }
  }

  async function doReject() {
    if (!rejectPid) return
    setBusyPid(rejectPid)
    try { await api.rejectPackage(rejectPid, reason || '我方拒绝该回稿'); toast('已记录拒绝', 'success'); setRejectPid(null); await onChanged() }
    catch (e: any) { toast(e.message, 'error') } finally { setBusyPid(null) }
  }

  return (
    <div className="main" style={{ maxWidth: 1400 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">📥 对方回稿收件与对照 · {d.contract.title}</h1>
          <div className="page-subtitle">对方的条款修改、整稿接受或拒绝都在这里留痕；回稿对照按稳定条款 id 匹配，插条/重排后仍能定位真正被改的条款与受影响引用。</div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/edit`)}>返回起草编辑</Button>
          <Button onClick={() => nav(`/contract/${cid}/compare`)}>打开版本对照</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/final`)}>定稿预览</Button>
        </div>
      </div>

      <div className={cn('readiness-banner', d.readiness.ready ? 'readiness-ready' : 'readiness-pending')}>
        <div className="readiness-icon">{d.readiness.ready ? '✓' : '⏳'}</div>
        <div style={{ flex: 1 }}><b>{d.readiness.ready ? '双方已同稿接受，可进入定稿' : '接受未齐备'}</b>
          <div className="muted" style={{ fontSize: 12.5 }}>A 方（我方）{d.readiness.a ? `已接受 ${d.readiness.a.content_hash.slice(0, 10)}…` : '未接受'}；B 方（对方）{d.readiness.b ? `已接受 ${d.readiness.b.content_hash.slice(0, 10)}…` : '未接受'}。</div>
        </div>
        {d.readiness.ready && <Button variant="success" onClick={() => nav(`/contract/${cid}/final`)}>去定稿</Button>}
      </div>

      {mergeError && <ErrorBox error={mergeError.error} />}

      <div className="card card-pad">
        <div className="card-title">对方回稿包（inbound · {inbound.length}）</div>
        {inbound.length === 0 && <Empty2 text="暂无对方回稿" hint="对方在收件模拟端应用正式稿后，可提出条款修改或整稿回传" />}
        {[...inbound].reverse().map((p) => (
          <div key={p.id} className="pkg-card" style={{ marginBottom: 14 }}>
            <div className="pkg-head">
              <Badge tone={p.format === 'full' ? 'purple' : 'cyan'}>{p.format === 'full' ? '对方整稿回件' : '对方变更回稿'}</Badge>
              <Badge tone={({ sent: 'blue', applied: 'green', rejected: 'red', withdrawn: 'gray' } as any)[p.status] || 'gray'}>{p.status}</Badge>
              <b>R{p.round_no}</b>
              <span className="muted" style={{ fontSize: 11.5, marginLeft: 'auto' }}>{fmtTime(p.created_at)}</span>
            </div>
            <div className="pkg-summary">{p.summary}</div>
            <div className="pkg-stats">
              {p.payload_stats.op_count != null && <Badge tone="gray">{p.payload_stats.op_count} 操作</Badge>}
              {p.payload_stats.ops_text_chars != null && <Badge tone="gray">改文 {p.payload_stats.ops_text_chars} 字</Badge>}
              {p.result_hash && <Badge tone="gray">结果哈希 {p.result_hash.slice(0, 10)}…</Badge>}
            </div>
            <div className="flex gap-8 wrap">
              <Button size="sm" variant="secondary" onClick={() => toggle(p)}>{expanded === p.id ? '收起' : '查看包与核验'}</Button>
              <Button size="sm" variant="primary" onClick={() => nav(`/contract/${cid}/compare?pkg=${p.id}`)}>📊 回稿对照（差异+受影响引用）</Button>
              <Button size="sm" variant="success" disabled={busyPid === p.id} onClick={() => adopt(p, 'merge_stable')}>{busyPid === p.id ? '合并中…' : '按稳定条款合并采纳'}</Button>
              <Button size="sm" variant="secondary" disabled={busyPid === p.id} onClick={() => adopt(p, 'replace')}>整份替换工作稿</Button>
              <Button size="sm" variant="danger" onClick={() => { setRejectPid(p.id); setReason('') }}>拒绝回稿</Button>
            </div>
            {expanded === p.id && detail[p.id] && <PackageReader detail={detail[p.id]} onViewDoc={(doc) => setDocModal({ title: `包内完整稿 ${p.id.slice(0, 12)}`, doc })} />}
          </div>
        ))}
      </div>

      <div className="card card-pad mt-16">
        <div className="card-title">我方发出的正式包</div>
        <OutboundMini cid={cid} packages={d.outbound_packages || []} />
      </div>

      <Modal open={!!rejectPid} onClose={() => setRejectPid(null)} title="拒绝对方回稿"
        footer={<><Button variant="ghost" onClick={() => setRejectPid(null)}>取消</Button>
          <Button variant="danger" onClick={doReject} disabled={busyPid === rejectPid}>确认拒绝</Button></>}>
        <Field label="拒绝理由"><textarea rows={4} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </Modal>

      <Modal open={!!docModal} wide onClose={() => setDocModal(null)} title={docModal?.title}>
        {docModal && <DocumentView doc={docModal.doc} />}
      </Modal>
    </div>
  )
}

function OutboundMini({ cid, packages }: { cid: string; packages: PackageBrief[] }) {
  const nav = useNavigate()
  if (packages.length === 0) return <div className="muted" style={{ fontSize: 12.5 }}>尚未发送。</div>
  return (
    <table className="ops-table">
      <thead><tr><th>轮次</th><th>规范</th><th>状态</th><th>时间</th><th></th></tr></thead>
      <tbody>
        {[...packages].reverse().map((p) => (
          <tr key={p.id}>
            <td>R{p.round_no}</td>
            <td><Badge tone={p.format === 'full' ? 'purple' : 'cyan'}>{p.format}</Badge></td>
            <td>{p.status}</td>
            <td>{fmtTime(p.created_at)}</td>
            <td><button className="btn-link" onClick={() => nav(`/contract/${cid}/compare?pkg=${p.id}`)}>对照</button></td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
