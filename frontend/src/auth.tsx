import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { api, getStoredAccountId, setStoredAccountId } from './api'
import type { Account } from './types'

interface AuthCtx {
  account: Account | null
  loading: boolean
  login: (username: string, password: string) => Promise<Account>
  logout: () => void
  refresh: () => Promise<void>
}

const Ctx = createContext<AuthCtx | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [account, setAccount] = useState<Account | null>(null)
  const [loading, setLoading] = useState(true)

  async function refresh() {
    const id = getStoredAccountId()
    if (!id) { setAccount(null); setLoading(false); return }
    try {
      const r = await api.me()
      setAccount(r.account)
    } catch {
      setStoredAccountId(null)
      setAccount(null)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void refresh() }, [])

  async function login(username: string, password: string) {
    const r = await api.login(username, password)
    setStoredAccountId(r.account.id)
    setAccount(r.account)
    return r.account
  }

  function logout() {
    setStoredAccountId(null)
    setAccount(null)
  }

  return <Ctx.Provider value={{ account, loading, login, logout, refresh }}>{children}</Ctx.Provider>
}

export function useAuth(): AuthCtx {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
