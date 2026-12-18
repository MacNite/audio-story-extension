import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Pause, Play, RotateCcw, Square } from 'lucide-react'
import { errorMessage } from '../../api/client'
import { jobApi } from '../../api/endpoints'
import type { Job } from '../../api/types'
import { isActive, upsertJob } from '../../hooks/useJobs'
import { cn } from '../../lib/cn'
import { formatEta, formatNumber, formatPercent, formatRelative, percent } from '../../lib/format'
import { JobStatusBadge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { ProgressBar } from '../ui/ProgressBar'
import { useToast } from '../ui/Toast'
import { RemedyActions, UsedTargets } from '../textai/AiStart'
import { isAiJobKind } from '../textai/aiLogic'
import { useAiRetry } from '../textai/useAiStart'

/** Fortschritt eines Auftrags: Schritt, Kapitel, erledigt/gesamt, Restzeit (nur wenn geliefert). */
export function JobProgressView({ job, className }: { job: Job; className?: string }) {
  const p = job.progress ?? {}
  const total = typeof p.total === 'number' ? p.total : 0
  const done = typeof p.done === 'number' ? p.done : 0
  const pct = percent(done, total)
  const eta = formatEta(p.eta_seconds)
  const running = isActive(job)
  return (
    <div className={cn('space-y-1.5', className)}>
      {running || job.status === 'succeeded' ? (
        <ProgressBar
          value={job.status === 'succeeded' ? 100 : pct}
          indeterminate={running && total === 0}
          label={`Fortschritt ${job.label}`}
          tone={job.status === 'paused' ? 'warning' : 'accent'}
        />
      ) : null}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
        {p.step ? <span className="font-medium text-fg/90">{p.step}</span> : null}
        {p.chapter ? <span className="truncate">· {p.chapter}</span> : null}
        {total > 0 && running ? (
          <span className="tabular-nums">
            · {formatNumber(Math.floor(done))}/{formatNumber(total)} ({formatPercent(pct)})
          </span>
        ) : null}
        {eta && running ? <span className="tabular-nums">· {eta}</span> : null}
      </div>
      {p.message ? <p className="text-xs text-subtle">{p.message}</p> : null}
    </div>
  )
}

export function JobCard({ job, compact }: { job: Job; compact?: boolean }) {
  const qc = useQueryClient()
  const toast = useToast()
  const control = useMutation({
    mutationFn: (action: 'pause' | 'resume' | 'cancel') => jobApi.control(job.id, action),
    onSuccess: (j) => upsertJob(qc, j),
    onError: (err) => {
      const e = errorMessage(err)
      toast.error(e.message, e.hint)
    },
  })
  const retry = useMutation({
    mutationFn: () => jobApi.retry(job.id),
    onSuccess: (j) => {
      upsertJob(qc, j)
      if (j.project_id) void qc.invalidateQueries({ queryKey: ['p', j.project_id] })
    },
    onError: (err) => {
      const e = errorMessage(err)
      toast.error(e.message, e.hint)
    },
  })
  // Text-KI: Wiederholung über denselben Weg wie der Start (aktuelle Zuordnung, Vorschau, Freigabe)
  const aiRetry = useAiRetry()
  const isAi = isAiJobKind(job.kind) && !!job.project_id
  const doRetry = () => (isAi ? void aiRetry.retry(job) : retry.mutate())
  const canPause = job.status === 'running' || job.status === 'queued' || job.status === 'waiting'
  return (
    <article
      className={cn('rounded-xl border border-line bg-surface-2 p-3', compact && 'p-2.5')}
      aria-label={`Auftrag ${job.label}`}
      data-testid="job-card"
      data-job-kind={job.kind}
      data-job-status={job.status}
    >
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold">{job.label}</p>
          <p className="text-[0.7rem] text-subtle">{formatRelative(job.started_at ?? job.created_at)}</p>
        </div>
        <JobStatusBadge status={job.status} />
      </div>
      <JobProgressView job={job} className="mt-2" />
      {job.status === 'failed' && (job.error || job.error_hint) ? (
        <div className="mt-2 rounded-lg bg-danger-soft px-2.5 py-1.5 text-xs" role="alert">
          <p className="font-semibold text-danger">{job.error ?? 'Fehlgeschlagen.'}</p>
          {job.error_hint ? <p className="mt-0.5 text-muted">{job.error_hint}</p> : null}
          <RemedyActions remedy={job.error_remedy} projectId={job.project_id} onReview={doRetry} className="mt-1.5" />
        </div>
      ) : null}
      {job.status === 'succeeded' && isAi ? <UsedTargets job={job} className="mt-2" /> : null}
      {isActive(job) || job.status === 'failed' || job.status === 'cancelled' ? (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {canPause ? (
            <Button size="sm" variant="ghost" icon={<Pause className="size-3.5" aria-hidden />} loading={control.isPending && control.variables === 'pause'} onClick={() => control.mutate('pause')}>
              Pausieren
            </Button>
          ) : null}
          {job.status === 'paused' ? (
            <Button size="sm" variant="ghost" icon={<Play className="size-3.5" aria-hidden />} loading={control.isPending && control.variables === 'resume'} onClick={() => control.mutate('resume')}>
              Fortsetzen
            </Button>
          ) : null}
          {isActive(job) ? (
            <Button size="sm" variant="ghost" icon={<Square className="size-3.5" aria-hidden />} loading={control.isPending && control.variables === 'cancel'} onClick={() => control.mutate('cancel')}>
              Abbrechen
            </Button>
          ) : null}
          {job.status === 'failed' || job.status === 'cancelled' ? (
            <Button size="sm" variant="secondary" icon={<RotateCcw className="size-3.5" aria-hidden />} loading={retry.isPending || aiRetry.isPending} onClick={doRetry} data-testid="job-retry">
              Erneut versuchen
            </Button>
          ) : null}
        </div>
      ) : null}
      {aiRetry.dialog}
    </article>
  )
}

/** Kompakte Inline-Anzeige für einen laufenden Auftrag innerhalb eines Schritts. */
export function InlineJob({ job, className }: { job: Job | null | undefined; className?: string }) {
  if (!job) return null
  if (!isActive(job) && job.status !== 'failed') return null
  return (
    <div className={cn('rounded-xl border border-accent/30 bg-accent-soft/50 p-3', job.status === 'failed' && 'border-danger/40 bg-danger-soft', className)} data-testid="inline-job" data-job-kind={job.kind}>
      <JobCard job={job} compact />
    </div>
  )
}
