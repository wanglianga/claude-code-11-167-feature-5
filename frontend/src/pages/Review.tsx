import { useCallback, useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { toast } from '../components/Toast'
import { Badge, Button, ErrorBox, Field, Spinner } from '../components/ui'
import { fmtTime } from '../protocol'
import type { ContractDetailInternal } from '../types'

export default function ReviewPage() {
  const { cid = '' } = useParams()
  const nav = useNavigate()
  const { account } = useAuth()
  const role = account?.role ?? ''
  const [d, setD] = useState<ContractDetailInternal | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [comment, setComment] = useState('')
  const [noteContent, setNoteContent] = useState('')
  const [noteRisk, setNoteRisk] = useState('high')

  const load = useCallback(async () => {
    try { setD(await api.getContract(cid) as ContractDetailInternal); setErr(null) } catch (e: any) { setErr(e.message) }
  }, [cid])
  useEffect(() => { void load() }, [load])

  if (err) return <div className="main"><ErrorBox error={{ message: err }} onRetry={load} /></div>
  if (!d) return <div className="main"><Spinner label="加载审核信息…" /></div>

  const rounds = [...d.review_rounds].reverse()
  const latest = d.review_rounds[d.review_rounds.length - 1]
  const revisionMatch = latest?.work_revision === d.contract.work_revision
  const canLegal = role === 'legal'
  const canApprove = role === 'approver'
  const canSubmit = role === 'officer'

  async function act(key: string, fn: () => Promise<any>, okMsg: string) {
    setBusy(key)
    try { await fn(); toast(okMsg, 'success'); await load() }
    catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
  }

  async function addNote() {
    if (!noteContent.trim()) { toast('请填写法务风险内容', 'error'); return }
    await act('note', () => api.addNote(cid, { content: noteContent, risk_level: noteRisk, category: '法务风险与修改意见' }), '法务备注已保存（私域）')
    setNoteContent('')
  }

  return (
    <div className="main" style={{ maxWidth: 1280 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">内部审核与批准 · {d.contract.title}</h1>
          <div className="page-subtitle">
            经办提交新稿 → 法务记录内部风险与修改意见（仅私域）→ 业务批准人批准与当前代次+哈希匹配的稿件后，经办才可发送正式回稿。
            批准绑定具体工作代次与内容哈希；批准后任何改字/改变量都会使批准失效。
          </div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/edit`)}>返回条款编辑 / 差异</Button>
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/inbox`)}>回稿收件</Button>
        </div>
      </div>

      <div className="private-banner">🔒 本页全部内容（法务备注、审核意见、批准记录）属于我方内部私域；对方账号与任何外部文书包均无法读取。当前身份：<b>{account?.display_name}（{role}）</b></div>

      <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 380px', alignItems: 'start' }}>
        <div className="grid gap-14">
          {/* 审核轮次 */}
          <div className="card card-pad">
            <div className="card-title">审核轮次（{d.review_rounds.length}）</div>
            {d.review_rounds.length === 0 && (
              <div className="empty"><div className="empty-text">尚未提交审核</div>
                <div className="empty-hint">{canSubmit ? '经办可在条款编辑页确认完整性后提交法务审核' : '请采购经办先提交审核'}</div>
                {canSubmit && <div style={{ marginTop: 14 }}><Button onClick={() => act('submit', () => api.submitReview(cid), '已提交法务审核')} disabled={busy === 'submit'}>{busy === 'submit' ? '提交中…' : '提交当前工作稿审核'}</Button></div>}
              </div>
            )}
            {rounds.map((r, idx) => {
              const isLatest = idx === 0
              return (
                <div key={r.id} className="note-card" style={{ marginBottom: 12, borderLeftColor: r.decision === 'approved' ? 'var(--green)' : r.decision === 'changes_requested' ? 'var(--red)' : 'var(--amber)' }}>
                  <div className="note-head">
                    <b>第 {r.seq} 轮审核</b>
                    <Badge tone={r.legal_status === 'cleared' ? 'green' : r.legal_status === 'flagged' ? 'red' : 'gray'}>
                      法务：{r.legal_status === 'cleared' ? '风险已清' : r.legal_status === 'flagged' ? '保留风险' : '待法务处理'}
                    </Badge>
                    <Badge tone={r.decision === 'approved' ? 'green' : r.decision === 'changes_requested' ? 'red' : 'amber'}>
                      批准：{r.decision === 'approved' ? '已批准' : r.decision === 'changes_requested' ? '要求修改' : '待批准'}
                    </Badge>
                    {isLatest && <Badge tone="blue">最新</Badge>}
                    <span className="muted" style={{ fontSize: 11.5, marginLeft: 'auto' }}>{fmtTime(r.submitted_at)}</span>
                  </div>
                  <div className="kv-grid" style={{ marginBottom: 8 }}>
                    <dt>提交人</dt><dd>{r.submitted_by_name || r.submitted_by}</dd>
                    <dt>绑定代次/哈希</dt><dd><code className="mono">R{r.work_revision} / {r.work_hash.slice(0, 16)}…</code>
                      {isLatest && !revisionMatch && <Badge tone="red" >当前稿已修改，此轮批准不再匹配</Badge>}</dd>
                    {r.legal_by_name && <><dt>法务结论</dt><dd>{r.legal_by_name}：{r.legal_comment || '（无附言）'} · {fmtTime(r.legal_at)}</dd></>}
                    {r.decision_by_name && <><dt>批准人</dt><dd>{r.decision_by_name}：{r.decision_comment || '（无附言）'} · {fmtTime(r.decision_at)}</dd></>}
                  </div>

                  {isLatest && r.decision === 'pending' && (
                    <div className="flex gap-8 wrap" style={{ borderTop: '1px dashed var(--line)', paddingTop: 10 }}>
                      {canLegal && r.legal_status === 'pending' && (
                        <>
                          <Button size="sm" variant="success" disabled={busy === `legal-clear-${r.id}`}
                            onClick={() => act(`legal-clear-${r.id}`, () => api.legalDecide(r.id, { decision: 'clear', comment: comment || '引用与变量已核对，风险可控' }), '法务已标记风险清除')}>
                            法务核对无误·风险已清
                          </Button>
                          <Button size="sm" variant="warning" disabled={busy === `legal-flag-${r.id}`}
                            onClick={() => act(`legal-flag-${r.id}`, () => api.legalDecide(r.id, { decision: 'flag', comment: comment || '存在需业务知悉的联动风险' }), '法务已保留风险标记')}>
                            保留风险提示
                          </Button>
                          <input style={{ maxWidth: 320 }} placeholder="法务结论附言（可选）" value={comment} onChange={(e) => setComment(e.target.value)} />
                        </>
                      )}
                      {canApprove && (
                        <>
                          <Button size="sm" variant="success" disabled={busy === `approve-${r.id}`}
                            onClick={() => act(`approve-${r.id}`, () => api.approve(r.id, { decision: 'approved', comment: comment || '同意按此稿出具正式回稿' }), '业务批准已通过，经办可发送正式稿')}>
                            ✅ 业务批准（批准当前确定稿）
                          </Button>
                          <Button size="sm" variant="danger" disabled={busy === `reject-${r.id}`}
                            onClick={() => act(`reject-${r.id}`, () => api.approve(r.id, { decision: 'changes_requested', comment: comment || '请按法务意见修改后重新提交' }), '已要求修改')}>
                            要求修改
                          </Button>
                          <input style={{ maxWidth: 320 }} placeholder="批准意见（可选）" value={comment} onChange={(e) => setComment(e.target.value)} />
                        </>
                      )}
                      {!canLegal && !canApprove && <span className="muted" style={{ fontSize: 12.5 }}>当前角色仅可查看审核状态。</span>}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>

        {/* 右：法务备注快速记录 + 风险清单 */}
        <div className="grid gap-14">
          <div className="card card-pad">
            <div className="card-title">法务风险与修改意见（私域）</div>
            {d.notes.length === 0 && <div className="muted" style={{ fontSize: 12.5 }}>暂无法务备注。</div>}
            {d.notes.map((n) => (
              <div key={n.id} className={cnNote(n.risk_level)} style={{ marginBottom: 10 }}>
                <div className="note-head">
                  <Badge tone={n.risk_level === 'high' ? 'red' : n.risk_level === 'medium' ? 'amber' : 'cyan'}>
                    {({ high: '高风险', medium: '中风险', low: '低风险' } as any)[n.risk_level] || n.risk_level}
                  </Badge>
                  <b style={{ fontSize: 12.5 }}>{n.author_name}</b>
                  <span className="muted" style={{ fontSize: 11 }}>{fmtTime(n.created_at)}</span>
                </div>
                <div className="note-body" style={{ fontSize: 12.5 }}>{n.content}</div>
                {n.suggestion && <div className="note-suggest" style={{ fontSize: 12 }}>意见：{n.suggestion}</div>}
              </div>
            ))}
            {canLegal && (
              <div style={{ borderTop: '1px solid var(--line)', paddingTop: 12 }}>
                <Field label="风险等级">
                  <select value={noteRisk} onChange={(e) => setNoteRisk(e.target.value)}>
                    <option value="high">高风险</option><option value="medium">中风险</option><option value="low">低风险</option>
                  </select>
                </Field>
                <Field label="风险记录 / 修改意见"><textarea rows={4} value={noteContent} onChange={(e) => setNoteContent(e.target.value)}
                  placeholder="例如：对方若只改违约期限而替换交付日定义，违约金起算会漂移……" /></Field>
                <Button onClick={addNote} disabled={busy === 'note'}>{busy === 'note' ? '保存中…' : '保存内部备注'}</Button>
              </div>
            )}
          </div>
          <div className="card card-pad">
            <div className="card-title">批准后下一步</div>
            <ol style={{ margin: 0, paddingLeft: 18, fontSize: 13, lineHeight: 2 }}>
              <li>经办回到条款编辑页，点击「发送正式稿」；</li>
              <li>选择 <b>整稿 FULL</b>（自足全文）或 <b>变更包 DELTA</b>（需对方基线）；</li>
              <li>系统再次校验引用/变量与批准哈希，并加乐观锁防并发；</li>
              <li>对方在收件模拟端核验、应用、回稿或接受；</li>
              <li>双方接受同一哈希稿后进入「待定稿」，可在定稿预览页确认。</li>
            </ol>
            {canSubmit && latest?.decision === 'approved' && revisionMatch && (
              <Button style={{ width: '100%', marginTop: 12 }} onClick={() => nav(`/contract/${cid}/edit`)}>去发送正式稿 →</Button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

function cnNote(level: string) {
  return `note-card risk-${level}`
}
