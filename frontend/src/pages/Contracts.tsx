import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, ApiClientError } from '../api'
import { useAuth } from '../auth'
import { toast } from '../components/Toast'
import { Badge, Button, Empty, Modal, Spinner } from '../components/ui'
import { STATUS_LABEL, fmtTime } from '../protocol'
import type { ContractSummary } from '../types'

const STATUS_TONE: Record<string, any> = {
  drafting: 'gray',
  negotiating: 'blue',
  ready_to_finalize: 'amber',
  finalized: 'green',
  terminated: 'red',
}

export default function Contracts() {
  const { account } = useAuth()
  const nav = useNavigate()
  const [list, setList] = useState<ContractSummary[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [template, setTemplate] = useState<'story' | 'blank' | 'scale100' | 'negotiation'>('story')
  const [title, setTitle] = useState('')

  const load = useCallback(async () => {
    setError(null)
    try {
      const r = await api.listContracts()
      setList(r.contracts)
    } catch (e: any) {
      setError(e.message)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  async function create() {
    setCreating(true)
    try {
      const body: any = { template }
      if (title.trim()) body.title = title.trim()
      const d = await api.createContract(body)
      toast('合同已创建（含初始稳定稿快照）', 'success')
      setCreateOpen(false)
      setTitle('')
      nav(`/contract/${d.contract.id}/edit`)
    } catch (e) {
      toast((e as ApiClientError).message || '创建失败', 'error')
    } finally {
      setCreating(false)
    }
  }

  const isCounter = account?.role === 'counterparty'

  return (
    <div className="main">
      <div className="page-header">
        <div>
          <h1 className="page-title">{isCounter ? '对方收件模拟端 · 合同列表' : '合同协商工作台'}</h1>
          <div className="page-subtitle">
            {isCounter
              ? '你以对方模拟账号身份查看收到的正式文书包；进入收件端核验两种规范、回稿、接受或拒绝。'
              : '采购经办起草、法务记录内部风险、业务批准后才发出正式回稿；所有交换事实与接受快照可追溯、可还原。'}
          </div>
        </div>
        {!isCounter && (
          <div className="page-actions">
            <Button variant="secondary" onClick={() => nav('/demo')}>演示与自检</Button>
            <Button onClick={() => setCreateOpen(true)}>＋ 新建合同</Button>
          </div>
        )}
      </div>

      {!isCounter && list && (
        <div className="stat-cards">
          <div className="stat-card"><div className="stat-num">{list.length}</div><div className="stat-label">合同总数</div></div>
          <div className="stat-card"><div className="stat-num">{list.filter((c) => c.status === 'negotiating').length}</div><div className="stat-label">协商中</div></div>
          <div className="stat-card"><div className="stat-num">{list.filter((c) => c.status === 'ready_to_finalize').length}</div><div className="stat-label">双方已接受·待定稿</div></div>
          <div className="stat-card"><div className="stat-num">{list.filter((c) => c.status === 'finalized').length}</div><div className="stat-label">已定稿</div></div>
        </div>
      )}

      {error && <div className="error-box"><div className="error-msg">{error}</div><Button size="sm" variant="secondary" onClick={load}>重试</Button></div>}
      {!list && !error && <Spinner label="加载合同列表…" />}
      {list && list.length === 0 && <Empty text="还没有合同" hint={isCounter ? '等待我方发送正式文书包' : '点击右上角“新建合同”，可选择示范故事合同或百条规模合同'} />}

      {list && list.length > 0 && (
        <div className="contract-grid">
          {list.map((c) => (
            <div key={c.id} className="card contract-card" onClick={() => nav(isCounter ? `/contract/${c.id}/inbox` : `/contract/${c.id}/edit`)}>
              <div className="cc-top">
                <div>
                  <div className="cc-code">{c.code} · {c.id.slice(0, 14)}</div>
                  <div className="cc-title">{c.title}</div>
                </div>
                <Badge tone={STATUS_TONE[c.status] || 'gray'}>{STATUS_LABEL[c.status] || c.status}</Badge>
              </div>
              <div className="cc-parties">
                <span>🏢 甲方：{c.party_a}</span>
                <span>🤝 乙方：{c.party_b}</span>
              </div>
              <div className="cc-meta">
                <Badge tone="blue">文书 {c.package_count} 包</Badge>
                {c.unread_count > 0 && <Badge tone="red">待处理 {c.unread_count}</Badge>}
                {c.readiness_ready
                  ? <Badge tone="green">双方同稿已接受</Badge>
                  : <Badge tone="gray">接受未齐备</Badge>}
                {c.demo_tag && <Badge tone="purple">演示:{c.demo_tag}</Badge>}
                <span className="muted" style={{ fontSize: 11.5, marginLeft: 'auto' }}>{fmtTime(c.updated_at)}</span>
              </div>
              <div className="cc-actions" onClick={(e) => e.stopPropagation()}>
                {!isCounter && <Button size="sm" variant="secondary" onClick={() => nav(`/contract/${c.id}/edit`)}>条款编辑</Button>}
                {!isCounter && <Button size="sm" variant="secondary" onClick={() => nav(`/contract/${c.id}/topics`)}>议题办理</Button>}
                {!isCounter && <Button size="sm" variant="secondary" onClick={() => nav(`/contract/${c.id}/review`)}>内部审核</Button>}
                <Button size="sm" variant={isCounter ? 'primary' : 'secondary'} onClick={() => nav(`/contract/${c.id}/inbox`)}>
                  {isCounter ? '对方收件端' : '回稿收件'}
                </Button>
                <Button size="sm" variant="secondary" onClick={() => nav(`/contract/${c.id}/compare`)}>对照</Button>
                <Button size="sm" variant={c.status === 'ready_to_finalize' || c.status === 'finalized' ? 'success' : 'secondary'}
                  onClick={() => nav(`/contract/${c.id}/final`)}>定稿预览</Button>
              </div>
            </div>
          ))}
        </div>
      )}

      <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="新建合同"
        footer={<>
          <Button variant="ghost" onClick={() => setCreateOpen(false)}>取消</Button>
          <Button onClick={create} disabled={creating}>{creating ? '创建中…' : '创建并进入编辑'}</Button>
        </>}>
        <div className="field">
          <span className="field-label">合同模板</span>
          <div className="role-grid" style={{ gridTemplateColumns: '1fr' }}>
            {([
              ['story', '示范故事合同（8 条 · 含交付日定义/违约期限联动/引用与变量）', '推荐用于演示“偷换定义”“删定义”'],
              ['negotiation', '协商合同（付款触发引用验收定义 + 保密条款 + 预置付款议题与各岗建议）', '推荐用于跨岗位议题演示（验收后30日 vs 发货后10日）'],
              ['scale100', '百条规模合同（100 条 × 100 字）', '用于双路字数与包体积核验'],
              ['blank', '空白合同', '从 0 起草，自行添加稳定条款'],
            ] as const).map(([key, label, hint]) => (
              <button key={key} type="button" className="role-card" style={{ borderColor: template === key ? 'var(--brand)' : undefined }}
                onClick={() => setTemplate(key)}>
                <div className="rc-name">{label}</div>
                <div className="rc-org">{hint}</div>
              </button>
            ))}
          </div>
        </div>
        <div className="field">
          <span className="field-label">合同标题（可选，留空用模板默认）</span>
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="例如：某产业园一期工程施工合同" />
        </div>
        <div className="field-hint">创建时会同时生成一份不可变初始快照；后续所有正式发送都必须经过法务记录与业务批准闸门。</div>
      </Modal>
    </div>
  )
}
