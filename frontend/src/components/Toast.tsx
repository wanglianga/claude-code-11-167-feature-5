import { useEffect, useState } from 'react'

type ToastKind = 'success' | 'error' | 'info'
interface ToastItem { id: number; kind: ToastKind; message: string }

let pushFn: ((kind: ToastKind, message: string) => void) | null = null

export function toast(message: string, kind: ToastKind = 'info', ttl = 4200) {
  pushFn?.(kind, message)
  if (kind === 'error') ttl = 7000
  window.setTimeout(() => {
    // 自动消失由 ToastStack 内部处理；这里仅占位保持调用签名
  }, ttl)
}

export function ToastStack() {
  const [items, setItems] = useState<ToastItem[]>([])
  useEffect(() => {
    pushFn = (kind, message) => {
      const id = Date.now() + Math.random()
      setItems((xs) => [...xs, { id, kind, message }])
      window.setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), 5200)
    }
    return () => { pushFn = null }
  }, [])
  return (
    <div className="toast-stack">
      {items.map((t) => (
        <div key={t.id} className={`toast toast-${t.kind}`}>
          <span>{t.kind === 'success' ? '✅' : t.kind === 'error' ? '⚠️' : 'ℹ️'}</span>
          <span>{t.message}</span>
        </div>
      ))}
    </div>
  )
}
