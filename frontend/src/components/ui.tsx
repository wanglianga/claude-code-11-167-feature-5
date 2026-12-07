import { useEffect, type CSSProperties, type ReactNode } from 'react'
import { cn } from '../protocol'

export function Badge({ children, tone = 'gray', title, style }: { children: ReactNode; tone?: 'gray' | 'blue' | 'green' | 'red' | 'amber' | 'purple' | 'cyan'; title?: string; style?: CSSProperties }) {
  return <span className={cn('badge', `badge-${tone}`)} title={title} style={style}>{children}</span>
}

export function Button({ children, onClick, variant = 'primary', size, disabled, type = 'button', title, className, style }: {
  children: ReactNode
  onClick?: (e: React.MouseEvent<HTMLButtonElement>) => void
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'success' | 'warning'
  size?: 'sm' | 'md'
  disabled?: boolean
  type?: 'button' | 'submit'
  title?: string
  className?: string
  style?: CSSProperties
}) {
  return (
    <button type={type} title={title} disabled={disabled} onClick={onClick} style={style}
      className={cn('btn', `btn-${variant}`, size === 'sm' && 'btn-sm', className)}>
      {children}
    </button>
  )
}

export function Modal({ open, onClose, title, children, wide, footer }: {
  open: boolean
  onClose?: () => void
  title: ReactNode
  children: ReactNode
  wide?: boolean
  footer?: ReactNode
}) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose?.() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])
  if (!open) return null
  return (
    <div className="modal-mask" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose?.() }}>
      <div className={cn('modal', wide && 'modal-wide')}>
        <div className="modal-head">
          <div className="modal-title">{title}</div>
          {onClose && <button className="modal-close" onClick={onClose} aria-label="关闭">×</button>}
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  )
}

export function Tabs({ tabs, active, onChange }: {
  tabs: { key: string; label: ReactNode; badge?: number | string; tone?: string }[]
  active: string
  onChange: (key: string) => void
}) {
  return (
    <div className="tabs">
      {tabs.map((t) => (
        <button key={t.key} className={cn('tab', active === t.key && 'tab-active')} onClick={() => onChange(t.key)}>
          {t.label}
          {t.badge !== undefined && t.badge !== 0 && <span className={cn('tab-badge', t.tone && `tab-badge-${t.tone}`)}>{t.badge}</span>}
        </button>
      ))}
    </div>
  )
}

export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-header">
      <div>
        <h1 className="page-title">{title}</h1>
        {subtitle && <div className="page-subtitle">{subtitle}</div>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  )
}

export function Empty({ text, hint }: { text: string; hint?: string }) {
  return (
    <div className="empty">
      <div className="empty-text">{text}</div>
      {hint && <div className="empty-hint">{hint}</div>}
    </div>
  )
}

export function Spinner({ label }: { label?: string }) {
  return <div className="spinner-wrap"><span className="spinner" />{label || '加载中…'}</div>
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const e = error as any
  return (
    <div className="error-box">
      <div className="error-title">操作未成功</div>
      <div className="error-msg">{e?.message || String(error)}</div>
      {e?.code && <div className="error-code">code: {e.code}{e.status ? ` · HTTP ${e.status}` : ''}</div>}
      {e?.details?.problems && (
        <ul className="problem-list">
          {e.details.problems.map((p: any, i: number) => (
            <li key={i}><b>[{p.code}]</b> {p.message}</li>
          ))}
        </ul>
      )}
      {onRetry && <Button size="sm" variant="secondary" onClick={onRetry}>重试</Button>}
    </div>
  )
}

export function ConfirmDialog({ open, title, message, confirmText = '确认', danger, onConfirm, onCancel, busy }: {
  open: boolean
  title: string
  message: ReactNode
  confirmText?: string
  danger?: boolean
  onConfirm: () => void
  onCancel: () => void
  busy?: boolean
}) {
  return (
    <Modal open={open} onClose={onCancel} title={title}
      footer={<>
        <Button variant="ghost" onClick={onCancel} disabled={busy}>取消</Button>
        <Button variant={danger ? 'danger' : 'primary'} onClick={onConfirm} disabled={busy}>{busy ? '处理中…' : confirmText}</Button>
      </>}>
      <div className="confirm-message">{message}</div>
    </Modal>
  )
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  )
}
