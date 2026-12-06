import React, { useEffect } from 'react'
import { useApp } from '../store'

export function ToastStack() {
  const { toasts, dismissToast } = useApp()
  return (
    <div className="toast-stack">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`} onClick={() => dismissToast(t.id)}>
          <div className="t-title">{t.title}</div>
          {t.message && <div className="t-msg">{t.message}</div>}
        </div>
      ))}
    </div>
  )
}

export function Modal({ open, onClose, title, children, footer, wide }: {
  open: boolean
  onClose: () => void
  title: React.ReactNode
  children: React.ReactNode
  footer?: React.ReactNode
  wide?: boolean
}) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
    }
  }, [open, onClose])
  if (!open) return null
  return (
    <div className="modal-mask" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className={`modal ${wide ? 'wide' : ''}`} role="dialog" aria-modal="true">
        <div className="modal-head">
          <h3 style={{ fontSize: 16 }}>{title}</h3>
          <button className="icon-btn" onClick={onClose} aria-label="关闭">✕</button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  )
}

export function Badge({ meta, text }: { meta: { label: string; cls: string }; text?: string }) {
  return <span className={`badge ${meta.cls}`}>{text ?? meta.label}</span>
}

export function Spinner({ dark }: { dark?: boolean }) {
  return <span className={`spinner ${dark ? 'dark' : ''}`} />
}

export function Loading({ text = '加载中…' }: { text?: string }) {
  return (
    <div className="loading-page">
      <Spinner dark />
      <div>{text}</div>
    </div>
  )
}

export function Empty({ icon = '📭', title, hint }: { icon?: string; title: string; hint?: string }) {
  return (
    <div className="empty">
      <div className="big">{icon}</div>
      <div style={{ fontWeight: 700, color: 'var(--ink-2)' }}>{title}</div>
      {hint && <div className="small mt-8">{hint}</div>}
    </div>
  )
}

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="card card-pad" style={{ borderColor: '#f3b4b4', background: '#fef7f7' }}>
      <div style={{ color: 'var(--red)', fontWeight: 700 }}>加载失败</div>
      <div className="small mt-8" style={{ color: 'var(--ink-2)' }}>{message}</div>
      {onRetry && <button className="btn btn-sm mt-12" onClick={onRetry}>重试</button>}
    </div>
  )
}

export function StatusBadge({ status, map }: { status: string; map: Record<string, { label: string; cls: string }> }) {
  const meta = map[status] ?? { label: status, cls: 'badge-gray' }
  return <Badge meta={meta} />
}

export function SectionTitle({ children, extra }: { children: React.ReactNode; extra?: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between mb-12">
      <h3 className="card-title">{children}</h3>
      {extra}
    </div>
  )
}
