import { AlertCircle, RotateCcw } from 'lucide-react'
import { errorMessage } from '../../api/client'
import { cn } from '../../lib/cn'
import { Button } from './Button'

/** Verständliche Fehleranzeige: Meldung + Abhilfe (hint) + optional „Erneut versuchen“. */
export function ErrorBox({
  error,
  message,
  hint,
  onRetry,
  retryLabel = 'Erneut versuchen',
  onDiscard,
  className,
  compact,
}: {
  error?: unknown
  message?: string | null
  hint?: string | null
  onRetry?: () => void
  retryLabel?: string
  /** Bietet „Verwerfen“ an, wenn die fehlgeschlagene Änderung aufgegeben werden darf */
  onDiscard?: () => void
  className?: string
  compact?: boolean
}) {
  const fromErr = error !== undefined && error !== null ? errorMessage(error) : null
  const msg = message ?? fromErr?.message ?? 'Unbekannter Fehler.'
  const h = hint ?? fromErr?.hint ?? null
  return (
    <div
      role="alert"
      className={cn(
        'flex items-start gap-3 rounded-xl border border-danger/40 bg-danger-soft text-fg',
        compact ? 'px-3 py-2 text-sm' : 'px-4 py-3',
        className,
      )}
    >
      <AlertCircle className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="font-semibold text-danger">{msg}</p>
        {h ? <p className="mt-0.5 text-sm text-muted">{h}</p> : null}
      </div>
      {onRetry ? (
        <Button size="sm" variant="secondary" icon={<RotateCcw className="size-3.5" aria-hidden />} onClick={onRetry}>
          {retryLabel}
        </Button>
      ) : null}
      {onDiscard ? (
        <Button size="sm" variant="ghost" onClick={onDiscard}>
          Verwerfen
        </Button>
      ) : null}
    </div>
  )
}

export function Notice({
  tone = 'info',
  title,
  children,
  icon,
  className,
  action,
  testId,
}: {
  tone?: 'info' | 'warning' | 'success' | 'neutral' | 'danger'
  title?: string
  children?: React.ReactNode
  icon?: React.ReactNode
  className?: string
  action?: React.ReactNode
  testId?: string
}) {
  const t = {
    info: 'border-info/35 bg-info-soft',
    warning: 'border-warning/40 bg-warning-soft',
    success: 'border-success/35 bg-success-soft',
    neutral: 'border-line bg-surface-2',
    danger: 'border-danger/40 bg-danger-soft',
  }[tone]
  const titleColor = {
    info: 'text-info',
    warning: 'text-warning',
    success: 'text-success',
    neutral: 'text-fg',
    danger: 'text-danger',
  }[tone]
  return (
    <div className={cn('flex items-start gap-3 rounded-xl border px-4 py-3 text-sm', t, className)} data-testid={testId}>
      {icon ? <span className={cn('mt-0.5 shrink-0', titleColor)}>{icon}</span> : null}
      <div className="min-w-0 flex-1">
        {title ? <p className={cn('font-semibold', titleColor)}>{title}</p> : null}
        {children ? <div className={cn('text-fg/90', title && 'mt-0.5')}>{children}</div> : null}
      </div>
      {action}
    </div>
  )
}
