// 极简 fetch 封装：统一注入 X-Account-Id、错误规范化、本地账号持久化。
import type { Account } from './types'

const ACCOUNT_KEY = 'cc_platform_account_id'

export function getStoredAccountId(): string | null {
  return localStorage.getItem(ACCOUNT_KEY)
}
export function setStoredAccountId(id: string | null) {
  if (id) localStorage.setItem(ACCOUNT_KEY, id)
  else localStorage.removeItem(ACCOUNT_KEY)
}

export class ApiClientError extends Error {
  status: number
  code: string
  details: any
  constructor(status: number, code: string, message: string, details?: any) {
    super(message)
    this.status = status
    this.code = code
    this.details = details
  }
}

async function request<T = any>(method: string, path: string, body?: any): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const accountId = getStoredAccountId()
  if (accountId) headers['X-Account-Id'] = accountId
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let resp: Response
  try {
    resp = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch (e) {
    throw new ApiClientError(0, 'NETWORK', `无法连接后端服务（${(e as Error).message}）。请确认 FastAPI 已在 8000 端口启动。`)
  }
  const text = await resp.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = { _raw: text }
  }
  if (!resp.ok) {
    const err = data?.error || {}
    throw new ApiClientError(resp.status, err.code || `HTTP_${resp.status}`,
      err.message || `请求失败（${resp.status}）`, err.details)
  }
  return data as T
}

export const api = {
  health: () => request('GET', '/api/health'),
  accounts: () => request<{ accounts: Account[] }>('GET', '/api/accounts'),
  login: (username: string, password: string) =>
    request<{ account: Account }>('POST', '/api/auth/login', { username, password }),
  me: () => request<{ account: Account }>('GET', '/api/me'),

  listContracts: () => request<{ contracts: any[] }>('GET', '/api/contracts'),
  createContract: (body: any) => request('POST', '/api/contracts', body),
  getContract: (cid: string) => request<any>('GET', `/api/contracts/${cid}`),
  exitContract: (cid: string, reason: string) =>
    request('POST', `/api/contracts/${cid}/exit`, { reason }),
  timeline: (cid: string) => request<{ timeline: any[] }>('GET', `/api/contracts/${cid}/timeline`),

  addClause: (cid: string, body: any) => request('POST', `/api/contracts/${cid}/clauses`, body),
  updateClause: (cid: string, clid: string, body: any) =>
    request('PATCH', `/api/contracts/${cid}/clauses/${clid}`, body),
  deleteClause: (cid: string, clid: string) =>
    request('DELETE', `/api/contracts/${cid}/clauses/${clid}`),
  moveClause: (cid: string, clid: string, direction: 'up' | 'down') =>
    request('POST', `/api/contracts/${cid}/clauses/${clid}/move`, { direction }),
  reorder: (cid: string, orderedIds: string[]) =>
    request('POST', `/api/contracts/${cid}/clauses/reorder`, { ordered_ids: orderedIds }),

  upsertVariable: (cid: string, body: any) => request('POST', `/api/contracts/${cid}/variables`, body),
  updateVariable: (vid: string, body: any) => request('PATCH', `/api/variables/${vid}`, body),
  deleteVariable: (vid: string) => request('DELETE', `/api/variables/${vid}`),

  validation: (cid: string) => request<any>('GET', `/api/contracts/${cid}/validation`),
  workingDiff: (cid: string) => request<any>('GET', `/api/contracts/${cid}/working-diff`),
  snapshots: (cid: string) => request<{ snapshots: any[] }>('GET', `/api/contracts/${cid}/snapshots`),
  snapshot: (sid: string) => request<any>('GET', `/api/snapshots/${sid}`),
  compare: (cid: string, left: string, right: string) =>
    request<any>('GET', `/api/contracts/${cid}/compare/${left}/${right}`),

  submitReview: (cid: string) => request('POST', `/api/contracts/${cid}/review/submit`),
  addNote: (cid: string, body: any) => request('POST', `/api/contracts/${cid}/notes`, body),
  updateNote: (nid: string, body: any) => request('PATCH', `/api/notes/${nid}`, body),
  legalDecide: (rid: string, body: any) => request('POST', `/api/reviews/${rid}/legal-decide`, body),
  approve: (rid: string, body: any) => request('POST', `/api/reviews/${rid}/approve`, body),

  issuePackage: (cid: string, body: any) => request('POST', `/api/contracts/${cid}/packages`, body),
  withdraw: (cid: string, pid: string) =>
    request('POST', `/api/contracts/${cid}/withdraw/${pid}`),
  getPackage: (pid: string) => request<any>('GET', `/api/packages/${pid}`),
  downloadUrl: (pid: string) => `/api/packages/${pid}/download`,
  async downloadPackageBlob(pid: string): Promise<Blob> {
    const headers: Record<string, string> = { Accept: 'application/json' }
    const accountId = getStoredAccountId()
    if (accountId) headers['X-Account-Id'] = accountId
    const resp = await fetch(`/api/packages/${pid}/download`, { headers })
    if (!resp.ok) {
      let msg = `下载失败（${resp.status}）`
      try { const j = await resp.json(); msg = j?.error?.message || msg } catch { /* ignore */ }
      throw new Error(msg)
    }
    return resp.blob()
  },
  applyPackage: (pid: string) => request<any>('POST', `/api/packages/${pid}/apply`),
  clearBaseline: (cid: string) =>
    request('POST', `/api/contracts/${cid}/inbox/clear-baseline`, {}),
  baselineRequest: (cid: string) =>
    request('POST', `/api/contracts/${cid}/baseline-request`, {}),
  counterReply: (cid: string, body: any) =>
    request('POST', `/api/contracts/${cid}/counter-reply`, body),
  fullReply: (cid: string, body: any) =>
    request('POST', `/api/contracts/${cid}/full-reply`, body),
  rejectPackage: (pid: string, reason: string) =>
    request('POST', `/api/packages/${pid}/reject`, { reason }),
  adoptReply: (pid: string, mode: 'replace' | 'merge_stable') =>
    request('POST', `/api/packages/${pid}/adopt`, { mode }),

  accept: (cid: string, body: any = {}) => request('POST', `/api/contracts/${cid}/accept`, body),
  finalize: (cid: string) => request('POST', `/api/contracts/${cid}/finalize`),
  acceptances: (cid: string) => request<{ acceptances: any[] }>('GET', `/api/contracts/${cid}/acceptances`),

  listTopics: (cid: string) => request<{ topics: any[] }>('GET', `/api/contracts/${cid}/topics`),
  createTopic: (cid: string, body: any) => request('POST', `/api/contracts/${cid}/topics`, body),
  topicDetail: (tid: string) => request<any>('GET', `/api/topics/${tid}`),
  addProposal: (tid: string, body: any) => request('POST', `/api/topics/${tid}/proposals`, body),
  withdrawProposal: (tid: string, pid: string) => request('POST', `/api/topics/${tid}/proposals/${pid}/withdraw`, {}),
  assembleTopic: (tid: string, body: any) => request('POST', `/api/topics/${tid}/assemble`, body),
  confirmTopic: (tid: string, body: any) => request<any>('POST', `/api/topics/${tid}/confirm`, body),
  closeTopic: (tid: string) => request<any>('POST', `/api/topics/${tid}/close`, {}),
  deployTopic: (tid: string) => request<any>('POST', `/api/topics/${tid}/deploy`, {}),
  recheckTopic: (tid: string, note: string) => request<any>('POST', `/api/topics/${tid}/recheck`, { note }),
  exportTopic: (tid: string) => request<any>('GET', `/api/topics/${tid}/export`),
  topicPrivate: (tid: string, q: string = '') => request<any>('GET', `/api/topics/${tid}/private${q}`),
  topicPreview: (tid: string) => request<any>('GET', `/api/topics/${tid}/outbound-preview`),
  offboard: (accountId: string, reason: string) => request<any>('POST', '/api/accounts/offboard', { account_id: accountId, reason }),

  demoReset: () => request('POST', '/api/demo/reset', {}),
  demoVerify: () => request<any>('POST', '/api/demo/verify', {}),
  demoScenario: (name: string) => request<any>('POST', `/api/demo/scenario/${name}`, {}),
}
