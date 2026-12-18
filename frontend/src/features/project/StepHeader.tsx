import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { jobApi } from '../../api/endpoints'
import type { StepInfo } from '../../api/types'
import { StepStatusBadge } from '../../components/ui/Badge'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { SaveStatus } from '../../components/ui/SaveStatus'
import { upsertJob } from '../../hooks/useJobs'
import { isAiJob } from '../../components/textai/aiLogic'
import { useAiRetry } from '../../components/textai/useAiStart'
import { STEP_COUNT, stepDef } from './steps'

export function StepHeader({
  n,
  info,
  actions,
  children,
  projectId,
}: {
  n: number
  info: StepInfo | undefined
  actions?: ReactNode
  children?: ReactNode
  projectId: string
}) {
  const def = stepDef(n)
  const qc = useQueryClient()
  const retry = useMutation({
    mutationFn: (jobId: string) => jobApi.retry(jobId),
    onSuccess: (j) => {
      upsertJob(qc, j)
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
    },
  })
  const aiRetry = useAiRetry()
  const [aiError, setAiError] = useState<unknown>(null)
  const doRetry = async (jobId: string) => {
    setAiError(null)
    try {
      const job = await jobApi.get(jobId)
      if (isAiJob(job) && job.project_id) await aiRetry.retry(job, setAiError)
      else retry.mutate(jobId)
    } catch (err) {
      setAiError(err)
    }
  }
  return (
    <header className="space-y-4 border-b border-line pb-5">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        <div className="min-w-[min(100%,17rem)] flex-1">
          <p className="hw-eyebrow">
            Schritt {String(n).padStart(2, '0')} von {String(STEP_COUNT).padStart(2, '0')}
            {def.optional ? ' · optional' : ''}
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-3">
            <h1 className="font-display text-2xl font-semibold md:text-3xl">{def.title}</h1>
            {info ? <StepStatusBadge status={info.status} /> : null}
          </div>
          {info?.detail ? <p className="mt-1.5 text-sm text-muted" data-testid="step-detail">{info.detail}</p> : null}
        </div>
        <div className="flex flex-col items-start gap-2 sm:items-end">
          <SaveStatus />
          {actions ? <div className="flex flex-wrap gap-2 sm:justify-end">{actions}</div> : null}
        </div>
      </div>
      {children ? <div className="max-w-3xl text-sm text-muted">{children}</div> : null}
      {info?.stale?.length ? (
        <div className="flex items-start gap-3 rounded-xl border border-warning/40 bg-warning-soft px-4 py-3 text-sm" data-testid="stale-notice">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
          <div>
            <p className="font-semibold text-warning">Veraltet – Ergebnisse passen nicht mehr zum aktuellen Stand</p>
            <ul className="mt-1 list-disc pl-4 text-fg/90">
              {info.stale.map((s) => (
                <li key={s}>{s}</li>
              ))}
            </ul>
            <p className="mt-1 text-xs text-muted">Freigegebene Versionen bleiben erhalten und sichtbar.</p>
          </div>
        </div>
      ) : null}
      {info?.last_error && info.status !== 'laeuft' ? (
        <ErrorBox
          message={info.last_error.message ?? 'Der letzte Auftrag ist fehlgeschlagen.'}
          hint={info.last_error.hint}
          onRetry={() => void doRetry(info.last_error!.job_id)}
        />
      ) : null}
      {retry.error ? <ErrorBox error={retry.error} compact /> : null}
      {aiError ? <ErrorBox error={aiError} compact /> : null}
      {aiRetry.dialog}
    </header>
  )
}
