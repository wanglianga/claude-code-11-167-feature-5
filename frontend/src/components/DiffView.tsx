import type { AffectedRef, DiffReport, DiffSegment, Problem, VariableChange } from '../types'
import { renderTokens } from '../protocol'
import { Badge } from './ui'

export function DiffSegmentsView({ segments, className }: { segments: DiffSegment[] | null | undefined; className?: string }) {
  if (!segments) return null
  return (
    <span className={`diff-text ${className || ''}`}>
      {segments.map((s, i) => (
        <span key={i} className={s.op === 'equal' ? 'diff-eq' : s.op === 'add' ? 'diff-add' : 'diff-del'}>
          {s.text}
        </span>
      ))}
    </span>
  )
}

export function ProblemList({ problems }: { problems: Problem[] }) {
  if (!problems?.length) return null
  return (
    <div className="problem-panel">
      <div className="problem-panel-title">完整性问题（{problems.length}）</div>
      <ul className="problem-list">
        {problems.map((p, i) => (
          <li key={i} className={p.severity === 'error' ? 'problem-error' : 'problem-warning'}>
            <Badge tone={p.severity === 'error' ? 'red' : 'amber'}>{p.code}</Badge>
            <span>{p.message}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

const REASON_LABEL: Record<string, string> = {
  target_changed: '被引用定义/条款内容变更',
  source_changed: '引用方条款本身变更',
  target_reordered: '目标条款序号重排（身份不变）',
  target_deleted: '目标条款被删除（悬空）',
}

export function AffectedRefsView({ refs }: { refs: AffectedRef[] }) {
  if (!refs?.length) return <div className="muted">本轮没有受影响的显式引用。</div>
  return (
    <div className="ref-list">
      {refs.map((r, i) => (
        <div key={i} className={`ref-card ${r.reasons.includes('target_deleted') ? 'ref-danger' : ''}`}>
          <div className="ref-flow">
            <span className="ref-node">第?条 {r.source_title}</span>
            <span className="ref-arrow">⟦r⟧ →</span>
            <span className="ref-node ref-target">{r.old_label ? r.old_label.replace(/^第\d+条/, `第?条`) : r.target_title}</span>
          </div>
          <div className="ref-labels">
            {r.old_label && <span className="ref-label-old">{r.old_label}</span>}
            <span className="ref-arrow-small">→</span>
            {r.new_label && <span className="ref-label-new">{r.new_label}</span>}
          </div>
          <div className="ref-reasons">
            {r.reasons.map((rs) => <Badge key={rs} tone={rs === 'target_deleted' ? 'red' : rs === 'target_changed' ? 'amber' : 'blue'}>{REASON_LABEL[rs] || rs}</Badge>)}
          </div>
        </div>
      ))}
    </div>
  )
}

export function VariableChangesView({ changes }: { changes: VariableChange[] }) {
  if (!changes?.length) return <div className="muted">本轮没有变量值/单位变更。</div>
  return (
    <div className="var-change-list">
      {changes.map((v) => (
        <div key={v.key} className="var-change-card">
          <div className="var-change-head">
            <code className="mono">{v.key}</code>
            <Badge tone={v.change === 'added' ? 'green' : v.change === 'deleted' ? 'red' : 'amber'}>
              {v.change === 'added' ? '新增变量' : v.change === 'deleted' ? '删除变量' : '变量变更'}
            </Badge>
            {v.changes && Object.entries(v.changes).map(([field, ch]) => (
              <span key={field} className="var-field-change">
                <span className="muted">{field}：</span>
                <del className="diff-del-text">{String(ch.old || '∅')}</del>
                <span className="arrow">→</span>
                <ins className="diff-add-text">{String(ch.new || '∅')}</ins>
              </span>
            ))}
            {v.change !== 'modified' && (v.new || v.old) && (
              <span className="var-brief">{(v.new || v.old).label} = {(v.new || v.old).value}{(v.new || v.old).unit}</span>
            )}
          </div>
          {v.usage_locations && v.usage_locations.length > 0 && (
            <div className="var-usages">
              <span className="muted">所有使用位置（可追溯，非全文搜索猜测）：</span>
              {v.usage_locations.map((u, i) => (
                <Badge key={i} tone="cyan">{u.clause_title || u.clause_id}</Badge>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

/** 完整差异报告：内容差异 + 序号重排 + 变量 + 受影响引用 + 问题。 */
export function DiffReportView({ report, onJumpClause }: { report: DiffReport; onJumpClause?: (id: string) => void }) {
  const s = report.summary
  return (
    <div className="diff-report">
      <div className="diff-summary-row">
        <Badge tone="green">新增 {s.added}</Badge>
        <Badge tone="red">删除 {s.deleted}</Badge>
        <Badge tone="amber">修改 {s.modified}</Badge>
        <Badge tone="blue">序号重排 {s.reordered}</Badge>
        <Badge tone="purple">变量变更 {s.variables_changed}</Badge>
        <Badge tone="cyan">受影响引用 {s.affected_refs}</Badge>
        {s.errors > 0 && <Badge tone="red">阻断问题 {s.errors}</Badge>}
      </div>

      <ProblemList problems={report.problems} />

      {report.added.length > 0 && (
        <section className="diff-section">
          <h4>新增条款（稳定身份）</h4>
          {report.added.map((c) => (
            <div key={c.id} className="clause-diff-card clause-added">
              <div className="clause-diff-head">
                <Badge tone="green">新 · 显示第{c.no}条</Badge>
                <b>{c.title}</b>
                <code className="mono dim">{c.id}</code>
              </div>
              <div className="clause-text">{c.text}</div>
            </div>
          ))}
        </section>
      )}

      {report.deleted.length > 0 && (
        <section className="diff-section">
          <h4>删除条款</h4>
          {report.deleted.map((c) => (
            <div key={c.id} className="clause-diff-card clause-deleted">
              <div className="clause-diff-head">
                <Badge tone="red">删 · 原显示第{c.no}条</Badge>
                <b>{c.title}</b>
                <code className="mono dim">{c.id}</code>
              </div>
              <div className="clause-text"><DiffSegmentsView segments={[{ op: 'del', text: c.text }]} /></div>
            </div>
          ))}
        </section>
      )}

      {report.modified.length > 0 && (
        <section className="diff-section">
          <h4>内容实际差异（红字/绿字）</h4>
          {report.modified.map((m) => (
            <div key={m.id} className="clause-diff-card">
              <div className="clause-diff-head">
                <Badge tone="amber">改</Badge>
                <span className="muted">第{m.old_no}条 → 第{m.new_no}条</span>
                <b onClick={onJumpClause ? () => onJumpClause(m.id) : undefined}
                   className={onJumpClause ? 'link-like' : ''}>{m.new_title}</b>
                <code className="mono dim">{m.id}</code>
                {m.field_changes.map((f) => <Badge key={f} tone="gray">{f === 'title' ? '标题' : '正文'}</Badge>)}
              </div>
              {m.title_diff && m.old_title !== m.new_title && (
                <div className="clause-title-diff"><DiffSegmentsView segments={m.title_diff} /></div>
              )}
              {m.text_diff && <div className="clause-text"><DiffSegmentsView segments={m.text_diff} /></div>}
            </div>
          ))}
        </section>
      )}

      {report.order_changes.length > 0 && (
        <section className="diff-section">
          <h4>序号重排（编号只是当前显示顺序，稳定 id 不变）</h4>
          <div className="order-table">
            <div className="order-row order-head"><span>稳定条款</span><span>原显示</span><span>现显示</span></div>
            {report.order_changes.map((o) => (
              <div key={o.id} className="order-row">
                <span><code className="mono">{o.id}</code> {o.title}</span>
                <span className="old-no">第{o.old_no}条</span>
                <span className="new-no">第{o.new_no}条</span>
              </div>
            ))}
          </div>
        </section>
      )}

      {report.variable_changes.length > 0 && (
        <section className="diff-section">
          <h4>具名变量变更（金额/期限只有一个明确值与单位）</h4>
          <VariableChangesView changes={report.variable_changes} />
        </section>
      )}

      {report.affected_refs.length > 0 && (
        <section className="diff-section">
          <h4>受影响引用（插条 / 定义被改 / 序号重排后同步核对）</h4>
          <AffectedRefsView refs={report.affected_refs} />
        </section>
      )}
    </div>
  )
}

/** 完整合同只读渲染（定稿预览 / 快照还原 / 包内全文）。 */
export function DocumentView({ doc, highlightIds }: { doc: any; highlightIds?: string[] }) {
  return (
    <div className="document-view">
      <div className="doc-title">{doc.title}</div>
      <div className="doc-parties">
        <span>发包人（甲方）：{doc.party_a}</span>
        <span>承包人（乙方）：{doc.party_b}</span>
      </div>
      <div className="doc-vars-bar">
        {doc.variables?.map((v: any) => (
          <span key={v.key} className="doc-var-chip" title={`${v.label}（${v.kind}）`}>
            {v.label}：<b>{renderTokens(`${v.value}${v.unit || ''}`, doc).map((t, i) => t.text).join('')}</b>
            <code className="mono dim">{v.key}</code>
          </span>
        ))}
      </div>
      {doc.clauses?.map((c: any, i: number) => (
        <section key={c.id} id={`doc-clause-${c.id}`} className={`doc-clause ${highlightIds?.includes(c.id) ? 'doc-clause-hl' : ''}`}>
          <h3>第{i + 1}条　{c.title} <code className="mono dim clause-stable-id">{c.id}</code></h3>
          <p>
            {renderTokens(c.text, doc).map((t, k) => (
              <span key={k} className={
                t.kind === 'var' ? 'tok-var' : t.kind === 'ref' ? 'tok-ref' : t.kind === 'unknown' ? 'tok-unknown' : ''
              } title={t.key ? `变量 ${t.key}` : t.target ? `引用条款 ${t.target}` : undefined}>{t.text}</span>
            ))}
          </p>
        </section>
      ))}
    </div>
  )
}
