import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../api'
import { toast } from '../components/Toast'
import { Badge, Button, ErrorBox, Modal, Spinner } from '../components/ui'
import { DiffReportView, DocumentView } from '../components/DiffView'
import { cn, fmtTime } from '../protocol'
import type { DiffReport } from '../types'

interface SnapOption {
  id: string; seq: number; side: string; kind: string; content_hash: string
  package_id: string | null; parent_snapshot_id: string | null; round_no: number; created_at: string
  author_name?: string
}

export default function ComparePage() {
  const { cid = '' } = useParams()
  const nav = useNavigate()
  const [search] = useSearchParams()
  const pkgParam = search.get('pkg')
  const [snaps, setSnaps] = useState<SnapOption[] | null>(null)
  const [leftId, setLeftId] = useState('')
  const [rightId, setRightId] = useState('')
  const [report, setReport] = useState<DiffReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<any>(null)
  const [docModal, setDocModal] = useState<{ title: string; doc: any } | null>(null)
  const [busyAdopt, setBusyAdopt] = useState<string | null>(null)

  const loadSnaps = useCallback(async () => {
    const r = await api.snapshots(cid)
    const list: SnapOption[] = r.snapshots
    setSnaps(list)
    if (pkgParam) {
      const linked = list.filter((s) => s.package_id === pkgParam)
      const right = linked.sort((a, b) => b.seq - a.seq)[0] ?? list[list.length - 1]
      const idx = list.findIndex((s) => s.id === right?.id)
      const left = right?.parent_snapshot_id ? list.find((s) => s.id === right.parent_snapshot_id)
        : idx > 0 ? list[idx - 1] : list[0]
      if (right) { setRightId(right.id); setLeftId(left?.id ?? right.id) }
    } else if (list.length >= 2) {
      setRightId(list[list.length - 1].id)
      setLeftId(list[list.length - 2].id)
    } else if (list.length === 1) {
      setRightId(list[0].id); setLeftId(list[0].id)
    }
  }, [cid, pkgParam])

  useEffect(() => { void loadSnaps() }, [loadSnaps])

  const runCompare = useCallback(async (l?: string, r?: string) => {
    const L = l ?? leftId, R = r ?? rightId
    if (!L || !R) { toast('请选择两个确定稿版本', 'error'); return }
    setLoading(true); setErr(null)
    try { setReport(await api.compare(cid, L, R)) } catch (e) { setErr(e) } finally { setLoading(false) }
  }, [cid, leftId, rightId])

  useEffect(() => {
    if (leftId && rightId) void runCompare(leftId, rightId)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [leftId, rightId])

  const rightSnap = useMemo(() => snaps?.find((s) => s.id === rightId), [snaps, rightId])
  const isInboundReply = !!rightSnap && rightSnap.side === 'B' && String(rightSnap.kind).startsWith('inbound') && !!rightSnap.package_id

  async function viewDoc(sid: string, title: string) {
    try { const s = await api.snapshot(sid); setDocModal({ title, doc: s.doc }) } catch (e: any) { toast(e.message, 'error') }
  }

  async function adopt(mode: 'replace' | 'merge_stable') {
    if (!rightSnap?.package_id) return
    if (!confirm(mode === 'merge_stable' ? '按稳定 id 三方合并采纳该回稿？' : '整份替换工作稿？')) return
    setBusyAdopt(mode)
    try {
      await api.adoptReply(rightSnap.package_id, mode)
      toast('已采纳，请回到编辑页重新审核批准后发送', 'success')
      nav(`/contract/${cid}/edit`)
    } catch (e: any) { toast(e?.details?.conflicts ? '合并存在冲突：' + e.message : e.message, 'error', 8000) }
    finally { setBusyAdopt(null) }
  }

  return (
    <div className="main" style={{ maxWidth: 1400 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">回稿对照 · 实际内容差异与受影响引用</h1>
          <div className="page-subtitle">按稳定条款 id 匹配两版确定稿；插条、删除定义、序号重排、变量改值都会同时给出内容差异与引用影响，绝不按当前“第几条”套旧改动。</div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/inbox`)}>返回收件箱</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/final`)}>定稿预览</Button>
        </div>
      </div>

      <div className="card card-pad" style={{ marginBottom: 14 }}>
        <div className="flex gap-12 wrap center">
          <div className="flex gap-8 center" style={{ flex: 1, minWidth: 280 }}>
            <Badge tone="gray">基线/旧稿（左）</Badge>
            <select value={leftId} onChange={(e) => setLeftId(e.target.value)} style={{ maxWidth: 460 }}>
              {snaps?.map((s) => <option key={s.id} value={s.id}>{s.seq}·{s.side}·{s.kind}·R{s.round_no}·{s.content_hash.slice(0, 10)}·{fmtTime(s.created_at)}</option>)}
            </select>
          </div>
          <span style={{ fontSize: 20 }}>⇄</span>
          <div className="flex gap-8 center" style={{ flex: 1, minWidth: 280 }}>
            <Badge tone="blue">新稿/回稿（右）</Badge>
            <select value={rightId} onChange={(e) => setRightId(e.target.value)} style={{ maxWidth: 460 }}>
              {snaps?.map((s) => <option key={s.id} value={s.id}>{s.seq}·{s.side}·{s.kind}·R{s.round_no}·{s.content_hash.slice(0, 10)}·{fmtTime(s.created_at)}</option>)}
            </select>
          </div>
          <Button onClick={() => runCompare()} disabled={loading}>{loading ? '对照中…' : '重新对照'}</Button>
        </div>
        {report && (
          <div className="flex gap-8 wrap mt-12">
            <Button size="sm" variant="secondary" onClick={() => viewDoc(leftId, `左稿全文 ${leftId.slice(0, 10)}`)}>查看左稿完整合同</Button>
            <Button size="sm" variant="secondary" onClick={() => viewDoc(rightId, `右稿全文 ${rightId.slice(0, 10)}`)}>查看右稿完整合同</Button>
            {isInboundReply && (
              <>
                <Button size="sm" variant="success" disabled={busyAdopt === 'merge_stable'} onClick={() => adopt('merge_stable')}>
                  {busyAdopt === 'merge_stable' ? '合并中…' : '按稳定条款合并采纳此回稿'}
                </Button>
                <Button size="sm" variant="secondary" disabled={busyAdopt === 'replace'} onClick={() => adopt('replace')}>整份替换工作稿</Button>
              </>
            )}
          </div>
        )}
      </div>

      {!snaps && <Spinner label="加载版本快照…" />}
      {err && <ErrorBox error={err} onRetry={() => runCompare()} />}
      {loading && <Spinner label="计算差异与引用影响…" />}
      {report && !loading && <div className="card card-pad"><DiffReportView report={report} /></div>}

      <Modal open={!!docModal} wide onClose={() => setDocModal(null)} title={docModal?.title}>
        {docModal && <DocumentView doc={docModal.doc} />}
      </Modal>
    </div>
  )
}
