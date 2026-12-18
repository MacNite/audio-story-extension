import type { ReactNode } from 'react'
import { AlertTriangle, CheckCircle2, CircleDashed, CircleSlash, Clock, Loader2, Lock, PauseCircle, XCircle, Pencil, ShieldCheck } from 'lucide-react'
import { cn } from '../../lib/cn'
import type { JobStatus, StepStatus } from '../../api/types'

export type Tone = 'neutral' | 'accent' | 'success' | 'warning' | 'danger' | 'info'

const tones: Record<Tone, string> = {
  neutral: 'bg-surface-3 text-muted border-line',
  accent: 'bg-accent-soft text-accent-text border-accent/30',
  success: 'bg-success-soft text-success border-success/30',
  warning: 'bg-warning-soft text-warning border-warning/30',
  danger: 'bg-danger-soft text-danger border-danger/30',
  info: 'bg-info-soft text-info border-info/30',
}

export function Badge({
  tone = 'neutral',
  icon,
  children,
  className,
  title,
  wrap,
}: {
  tone?: Tone
  icon?: ReactNode
  children: ReactNode
  className?: string
  title?: string
  /** Langen Text umbrechen statt abschneiden (z. B. Hinweise in schmalen Karten). */
  wrap?: boolean
}) {
  return (
    <span
      title={title}
      className={cn(
        'inline-flex gap-1 border px-2 py-0.5 text-[0.72rem] leading-5 font-semibold',
        wrap ? 'items-start rounded-lg whitespace-normal' : 'items-center rounded-full whitespace-nowrap',
        tones[tone],
        className,
      )}
    >
      {icon}
      {children}
    </span>
  )
}

export const STEP_STATUS_LABEL: Record<StepStatus, string> = {
  offen: 'Offen',
  in_arbeit: 'In Arbeit',
  laeuft: 'Läuft',
  fertig: 'Fertig',
  freigegeben: 'Freigegeben',
  veraltet: 'Veraltet',
  fehler: 'Fehler',
  gesperrt: 'Gesperrt',
  optional: 'Optional',
}

const stepTone: Record<StepStatus, Tone> = {
  offen: 'neutral',
  in_arbeit: 'info',
  laeuft: 'accent',
  fertig: 'success',
  freigegeben: 'success',
  veraltet: 'warning',
  fehler: 'danger',
  gesperrt: 'neutral',
  optional: 'neutral',
}

export function StepStatusIcon({ status, className }: { status: StepStatus; className?: string }) {
  const c = cn('size-3.5', className)
  switch (status) {
    case 'fertig':
      return <CheckCircle2 className={c} aria-hidden />
    case 'freigegeben':
      return <ShieldCheck className={c} aria-hidden />
    case 'laeuft':
      return <Loader2 className={cn(c, 'animate-spin')} aria-hidden />
    case 'fehler':
      return <XCircle className={c} aria-hidden />
    case 'veraltet':
      return <AlertTriangle className={c} aria-hidden />
    case 'gesperrt':
      return <Lock className={c} aria-hidden />
    case 'in_arbeit':
      return <Pencil className={c} aria-hidden />
    case 'optional':
      return <CircleSlash className={c} aria-hidden />
    default:
      return <CircleDashed className={c} aria-hidden />
  }
}

export function StepStatusBadge({ status, className }: { status: StepStatus; className?: string }) {
  return (
    <Badge tone={stepTone[status]} icon={<StepStatusIcon status={status} />} className={className}>
      {STEP_STATUS_LABEL[status] ?? status}
    </Badge>
  )
}

export const JOB_STATUS_LABEL: Record<JobStatus, string> = {
  queued: 'Wartet',
  waiting: 'Wartet auf Ressourcen',
  running: 'Läuft',
  paused: 'Pausiert',
  succeeded: 'Fertig',
  failed: 'Fehlgeschlagen',
  cancelled: 'Abgebrochen',
}

const jobTone: Record<JobStatus, Tone> = {
  queued: 'neutral',
  waiting: 'neutral',
  running: 'accent',
  paused: 'warning',
  succeeded: 'success',
  failed: 'danger',
  cancelled: 'neutral',
}

export function JobStatusBadge({ status }: { status: JobStatus }) {
  const icon =
    status === 'running' ? (
      <Loader2 className="size-3 animate-spin" aria-hidden />
    ) : status === 'paused' ? (
      <PauseCircle className="size-3" aria-hidden />
    ) : status === 'failed' ? (
      <XCircle className="size-3" aria-hidden />
    ) : status === 'succeeded' ? (
      <CheckCircle2 className="size-3" aria-hidden />
    ) : (
      <Clock className="size-3" aria-hidden />
    )
  return (
    <Badge tone={jobTone[status]} icon={icon}>
      {JOB_STATUS_LABEL[status] ?? status}
    </Badge>
  )
}
