// 协议标记的客户端渲染（与后端 app/protocol.py 保持同一套语法与语义）。
import type { ContractDoc, DiffSegment } from './types'

export const VAR_RE = /⟦v:([A-Za-z0-9_.\-]+)⟧/g
export const REF_RE = /⟦r:([A-Za-z0-9_.\-]+)⟧/g

export function extractVarKeys(text: string): string[] {
  return Array.from(text.matchAll(VAR_RE), (m) => m[1])
}
export function extractRefIds(text: string): string[] {
  return Array.from(text.matchAll(REF_RE), (m) => m[1])
}

export function formatVarValue(v: { kind: string; value: string; unit: string }): string {
  let value = String(v.value ?? '')
  if (v.kind === 'amount') {
    const n = Number(value.replace(/,/g, ''))
    if (Number.isFinite(n)) value = Number.isInteger(n) ? n.toLocaleString('en-US') : n.toFixed(2)
  }
  return `${value}${v.unit ?? ''}`
}

export function clauseNumberMap(doc: ContractDoc): Record<string, number> {
  const m: Record<string, number> = {}
  doc.clauses.forEach((c, i) => { m[c.id] = i + 1 })
  return m
}

/** 把带标记的原文渲染为可读文本；未解析标记保留原样（校验面板会报问题）。 */
export function renderText(text: string, doc: ContractDoc): string {
  const varMap = new Map(doc.variables.map((v) => [v.key, v]))
  const noMap = clauseNumberMap(doc)
  const titleMap = new Map(doc.clauses.map((c) => [c.id, c.title]))
  let out = text || ''
  out = out.replace(VAR_RE, (_m, key: string) => {
    const v = varMap.get(key)
    return v ? formatVarValue(v) : _m
  })
  out = out.replace(REF_RE, (_m, id: string) => {
    if (id in noMap) return `第${noMap[id]}条《${titleMap.get(id) ?? ''}》`
    return _m
  })
  return out
}

export interface RenderedToken {
  kind: 'text' | 'var' | 'ref' | 'unknown'
  text: string
  key?: string
  target?: string
}

/** 渲染为带类型的 token 序列，供编辑器预览高亮。 */
export function renderTokens(text: string, doc: ContractDoc): RenderedToken[] {
  const tokens: RenderedToken[] = []
  const combined = new RegExp(`⟦v:([A-Za-z0-9_.\\-]+)⟧|⟦r:([A-Za-z0-9_.\\-]+)⟧`, 'g')
  let last = 0
  let m: RegExpExecArray | null
  const varMap = new Map(doc.variables.map((v) => [v.key, v]))
  const noMap = clauseNumberMap(doc)
  const titleMap = new Map(doc.clauses.map((c) => [c.id, c.title]))
  while ((m = combined.exec(text || '')) !== null) {
    if (m.index > last) tokens.push({ kind: 'text', text: text.slice(last, m.index) })
    if (m[1] !== undefined) {
      const v = varMap.get(m[1])
      tokens.push(v
        ? { kind: 'var', key: m[1], text: formatVarValue(v) }
        : { kind: 'unknown', key: m[1], text: m[0] })
    } else {
      const id = m[2]
      tokens.push(id in noMap
        ? { kind: 'ref', target: id, text: `第${noMap[id]}条《${titleMap.get(id) ?? ''}》` }
        : { kind: 'unknown', target: id, text: m[0] })
    }
    last = m.index + m[0].length
  }
  if (last < (text || '').length) tokens.push({ kind: 'text', text: text.slice(last) })
  return tokens
}

/** 字符级 diff（基于 LCS 回溯，文本量小；与后端 difflib 语义近似，用于即时预览）。 */
export function diffChars(oldText: string, newText: string): DiffSegment[] {
  const a = oldText || ''
  const b = newText || ''
  const n = a.length
  const m = b.length
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0))
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }
  const segs: DiffSegment[] = []
  let i = 0
  let j = 0
  const push = (op: DiffSegment['op'], text: string) => {
    if (!text) return
    const lastSeg = segs[segs.length - 1]
    if (lastSeg && lastSeg.op === op) lastSeg.text += text
    else segs.push({ op, text })
  }
  while (i < n && j < m) {
    if (a[i] === b[j]) { push('equal', a[i]); i++; j++ }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { push('del', a[i]); i++ }
    else { push('add', b[j]); j++ }
  }
  while (i < n) { push('del', a[i]); i++ }
  while (j < m) { push('add', b[j]); j++ }
  return segs
}

export function cn(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(' ')
}

export function fmtTime(iso?: string | null): string {
  if (!iso) return '—'
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    const p = (x: number) => String(x).padStart(2, '0')
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
  } catch {
    return iso
  }
}

export const STATUS_LABEL: Record<string, string> = {
  drafting: '起草中',
  negotiating: '协商中',
  ready_to_finalize: '双方已接受·待定稿',
  finalized: '已定稿',
  terminated: '已退出/终止',
}

export const ROLE_LABEL: Record<string, string> = {
  officer: '采购经办',
  legal: '法务',
  finance: '财务',
  approver: '业务负责人',
  counterparty: '对方模拟账号',
}

export const RISK_LABEL: Record<string, string> = { high: '高风险', medium: '中风险', low: '低风险' }
