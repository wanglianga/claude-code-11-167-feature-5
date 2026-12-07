import { useCallback, useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { toast } from '../components/Toast'
import { Badge, Button, ErrorBox, Modal, Spinner } from '../components/ui'
import { DocumentView } from '../components/DiffView'
import { fmtTime, STATUS_LABEL } from '../protocol'
import type { AcceptanceInfo, ContractDetail } from '../types'

export default function FinalPage() {
  const { cid = '' } = useParams()
  const nav = useNavigate()
  const { account } = useAuth()
  const isInternal = account?.role !== 'counterparty'
  const [d, setD] = useState<ContractDetail | null>(null)
  const [accs, setAccs] = useState<AcceptanceInfo[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [finalDoc, setFinalDoc] = useState<any>(null)
  const [restore, setRestore] = useState<{ acc: AcceptanceInfo; detail: any } | null>(null)

  const load = useCallback(async () => {
    try {
      const detail = await api.getContract(cid) as ContractDetail
      setD(detail); setErr(null)
      const ar = await api.acceptances(cid)
      setAccs(ar.acceptances)
      if (detail.readiness.latest_snapshot_id && (detail.readiness.ready || detail.contract.status === 'finalized')) {
        const s = await api.snapshot(detail.readiness.latest_snapshot_id)
        setFinalDoc(s.doc)
      }
    } catch (e: any) { setErr(e.message) }
  }, [cid])

  useEffect(() => { void load() }, [load])

  async function finalize() {
    if (!confirm('确认双方已就同一完整稿接受齐备？确认后生成定稿记录（本地，不调用电子签）。')) return
    setBusy(true)
    try {
      await api.finalize(cid)
      toast('已定稿：双方接受与完整合同哈希已绑定', 'success')
      await load()
    } catch (e: any) { toast(e.message, 'error') } finally { setBusy(false) }
  }

  async function restoreAcceptance(a: AcceptanceInfo) {
    try {
      const s = await api.snapshot(a.snapshot_id)
      setRestore({ acc: a, detail: s })
    } catch (e: any) { toast(e.message, 'error') }
  }

  if (err) return <div className="main"><ErrorBox error={{ message: err }} onRetry={load} /></div>
  if (!d) return <div className="main"><Spinner label="加载定稿信息…" /></div>

  const r = d.readiness
  const status = d.contract.status
  const internal = d.view === 'internal' ? d : null
  const finalRow = internal?.final ?? null

  return (
    <div className="main" style={{ maxWidth: 1200 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">完整定稿预览 · {d.contract.title}</h1>
          <div className="page-subtitle">
            双方接受齐备才进入「待定稿」；每一条接受都绑定当时可完整读取的确定稿快照与哈希，可随时还原。
            任一方之后改字或变量都会另开协商，旧接受不沿用到新稿。
          </div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/compare`)}>版本对照</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/inbox`)}>收件箱</Button>
          {isInternal && status !== 'finalized' && (
            <Button variant="success" disabled={!r.ready || busy} onClick={finalize}>{busy ? '定稿中…' : r.ready ? '🔒 确认定稿' : '等待双方同稿接受'}</Button>
          )}
        </div>
      </div>

      <div className={r.ready || status === 'finalized' ? 'readiness-banner readiness-ready' : 'readiness-banner readiness-pending'}>
        <div className="readiness-icon">{status === 'finalized' ? '🔒' : r.ready ? '✓' : '⏳'}</div>
        <div style={{ flex: 1 }}>
          <b>合同状态：{STATUS_LABEL[status] || status}{finalRow ? ` · 定稿时间 ${fmtTime(finalRow.finalized_at)}` : ''}</b>
          <div className="muted" style={{ fontSize: 12.5 }}>
            当前权威哈希：<code className="mono">{r.hash || '—'}</code>
            {finalRow && <>；定稿哈希 <code className="mono">{finalRow.content_hash}</code></>}
          </div>
        </div>
      </div>

      <div className="grid grid-2" style={{ marginBottom: 16 }}>
        <AcceptanceCard side="A" title="我方（建设企业）接受" acc={r.a} onRestore={restoreAcceptance} />
        <AcceptanceCard side="B" title="对方（模拟账号）接受" acc={r.b} onRestore={restoreAcceptance} />
      </div>

      {!r.ready && status !== 'finalized' && (
        <div className="card card-pad" style={{ marginBottom: 16 }}>
          <div className="card-title">如何达到双方同稿接受</div>
          <ol style={{ margin: 0, paddingLeft: 20, lineHeight: 2, fontSize: 13.5, color: 'var(--ink-2)' }}>
            <li>我方完成起草 → 法务记录风险 → 业务批准 → 发送整稿/变更包；</li>
            <li>对方在收件端核验并应用（变更包需基线匹配；基线被清则先补送整稿）；</li>
            <li>对方可提出条款修改（原子校验）、整稿接受或拒绝；</li>
            <li>双方对<b>同一内容哈希</b>的完整稿分别点击「接受当前完整稿」；</li>
            <li>接受齐备后本页出现「确认定稿」；定稿后任何修改都会开启新协商轮次。</li>
          </ol>
        </div>
      )}

      {finalDoc && (
        <div className="card card-pad" style={{ marginBottom: 16 }}>
          <div className="card-title">
            {status === 'finalized' ? '🔒 定稿完整合同（与双方接受哈希一致）' : '当前齐备接受的完整合同预览'}
            <Badge tone="green" style={{ marginLeft: 8 }}>{finalDoc.clauses?.length ?? 0} 条</Badge>
          </div>
          <DocumentView doc={finalDoc} />
        </div>
      )}

      <div className="card card-pad">
        <div className="card-title">历史接受记录与快照还原（{accs.length}）</div>
        <div className="grid gap-12">
          {accs.length === 0 && <div className="muted" style={{ fontSize: 13 }}>尚无接受记录。注意：看过包、下载包、评论某条意见都不会产生全约接受。</div>}
          {accs.map((a) => (
            <div key={a.id} className="accept-card">
              <div className="flex gap-8 center wrap">
                <Badge tone={a.side === 'A' ? 'blue' : 'amber'}>{a.side === 'A' ? '我方 A' : '对方 B'}</Badge>
                <b style={{ fontSize: 13.5 }}>{a.account_name || a.account_id}</b>
                <span className="muted" style={{ fontSize: 12 }}>{fmtTime(a.created_at)} · 第 {a.round_no ?? '?'} 轮</span>
                {a.superseded ? <Badge tone="gray">已被后续改稿取代（事实保留）</Badge> : <Badge tone="green">对应最新稿</Badge>}
                <span style={{ marginLeft: 'auto' }}>
                  <Button size="sm" variant="secondary" onClick={() => restoreAcceptance(a)}>还原当时完整合同</Button>
                </span>
              </div>
              <div className="muted" style={{ fontSize: 11.5 }}>
                acceptance <code className="mono">{a.id}</code> · snapshot <code className="mono">{a.snapshot_id}</code> · hash <code className="mono">{a.content_hash}</code>
                {a.package_id && <> · package <code className="mono">{a.package_id}</code></>}
              </div>
              {a.comment && <div style={{ fontSize: 12.5 }}>附言：{a.comment}</div>}
            </div>
          ))}
        </div>
      </div>

      <Modal open={!!restore} wide onClose={() => setRestore(null)}
        title={restore ? `接受还原：${restore.acc.account_name} 于 ${fmtTime(restore.acc.created_at)} 接受的确定稿` : ''}>
        {restore && (
          <>
            <div className="flex gap-8 wrap" style={{ marginBottom: 10 }}>
              <Badge tone={restore.detail.verification.hash_match ? 'green' : 'red'}>
                快照哈希核验 {restore.detail.verification.hash_match ? '通过' : '失败'}
              </Badge>
              <Badge tone="gray">快照 seq {restore.detail.snapshot.seq} · {restore.detail.snapshot.kind}</Badge>
              <Badge tone="gray">content_hash {restore.acc.content_hash.slice(0, 20)}…</Badge>
            </div>
            <DocumentView doc={restore.detail.doc} />
          </>
        )}
      </Modal>
    </div>
  )
}

function AcceptanceCard({ side, title, acc, onRestore }: { side: 'A' | 'B'; title: string; acc: AcceptanceInfo | null; onRestore: (a: AcceptanceInfo) => void }) {
  return (
    <div className="card card-pad">
      <div className="card-title"><Badge tone={side === 'A' ? 'blue' : 'amber'}>{side}</Badge>{title}</div>
      {acc ? (
        <div className="flex flex-col gap-6">
          <div><b>{acc.account_name || acc.account_id}</b> <span className="muted" style={{ fontSize: 12 }}>{fmtTime(acc.created_at)}</span></div>
          <div className="muted" style={{ fontSize: 12 }}>绑定快照：<code className="mono">{acc.snapshot_id}</code></div>
          <div className="muted" style={{ fontSize: 12 }}>完整稿哈希：<code className="mono">{acc.content_hash}</code></div>
          <Button size="sm" variant="secondary" onClick={() => onRestore(acc)}>读取该接受时的完整合同</Button>
        </div>
      ) : (
        <div className="muted" style={{ fontSize: 13 }}>尚未接受当前哈希稿。</div>
      )}
    </div>
  )
}
