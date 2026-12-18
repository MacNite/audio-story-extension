/**
 * Start-Hooks für Text-KI-Aufträge: Plan → (falls nötig) Übertragungsvorschau → Freigabe → Start.
 * „Abbrechen“ im Dialog erzeugt keinen Auftrag.
 */
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useState, type ReactNode } from 'react'
import { ApiError, errorMessage } from '../../api/client'
import { jobApi } from '../../api/endpoints'
import { textaiApi, textaiKeys, type AiJobKind, type Plan } from '../../api/textai'
import type { Job } from '../../api/types'
import { upsertJob } from '../../hooks/useJobs'
import { useToast } from '../ui/Toast'
import { TransferPreviewDialog } from './AiStart'
import { apiCode, userParams } from './aiLogic'

// ----------------------------------------------------------------------------- Start-Hook
export interface AiStartOptions {
  projectId: string
  kind: AiJobKind
  params: Record<string, unknown>
  /** Startet den Auftrag (bzw. wiederholt ihn) mit der Plan-ID der bestätigten Vorschau. */
  start: (planId: string | null) => Promise<Job>
  onStarted?: (job: Job) => void
  onError?: (err: unknown) => void
}

interface DialogState {
  opts: AiStartOptions
  plan: Plan
}

export function useAiStart(): {
  start: (opts: AiStartOptions) => Promise<void>
  isPending: boolean
  dialog: ReactNode
} {
  const qc = useQueryClient()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [state, setState] = useState<DialogState | null>(null)
  const [dialogError, setDialogError] = useState<unknown>(null)
  const [granting, setGranting] = useState<'job' | 'task' | null>(null)

  const finished = useCallback(
    (opts: AiStartOptions, job: Job) => {
      upsertJob(qc, job)
      void qc.invalidateQueries({ queryKey: ['p', opts.projectId] })
      opts.onStarted?.(job)
    },
    [qc],
  )

  const fail = useCallback(
    (opts: AiStartOptions, err: unknown) => {
      if (opts.onError) opts.onError(err)
      else {
        const e = errorMessage(err)
        toast.error(e.message, e.hint)
      }
    },
    [toast],
  )

  const start = useCallback(
    async (opts: AiStartOptions) => {
      setBusy(true)
      setDialogError(null)
      try {
        const plan = await textaiApi.plan(opts.projectId, opts.kind, opts.params)
        if (!plan.usable || plan.consent_required) {
          setState({ opts, plan })
          return
        }
        const job = await opts.start(plan.plan_id)
        finished(opts, job)
      } catch (err) {
        if (apiCode(err) === 'consent_required') {
          // Zwischenzeitlich geändert (Ziel, Modell, Quellen): neue Vorschau zeigen statt zu senden
          try {
            const plan = await textaiApi.plan(opts.projectId, opts.kind, opts.params)
            setState({ opts, plan })
            return
          } catch (err2) {
            fail(opts, err2)
            return
          }
        }
        fail(opts, err)
      } finally {
        setBusy(false)
      }
    },
    [finished, fail],
  )

  const grant = async (scope: 'job' | 'task') => {
    if (!state?.plan.plan_id) return
    setGranting(scope)
    setDialogError(null)
    try {
      await textaiApi.consent(state.plan.plan_id, scope)
      const job = await state.opts.start(state.plan.plan_id)
      const opts = state.opts
      setState(null)
      finished(opts, job)
    } catch (err) {
      setDialogError(err)
      // Plan veraltet → aktuellen Stand anzeigen, damit erneut geprüft werden kann
      if (apiCode(err) === 'consent_required' || (err instanceof ApiError && err.status === 409)) {
        try {
          const plan = await textaiApi.plan(state.opts.projectId, state.opts.kind, state.opts.params)
          setState({ opts: state.opts, plan })
        } catch {
          // Fehler bleibt sichtbar
        }
      }
    } finally {
      setGranting(null)
      void qc.invalidateQueries({ queryKey: textaiKeys.project(state.opts.projectId) })
    }
  }

  const close = () => {
    setState(null)
    setDialogError(null)
  }

  const dialog = state ? (
    <TransferPreviewDialog
      plan={state.plan}
      projectId={state.opts.projectId}
      error={dialogError}
      granting={granting}
      onCancel={close}
      onGrant={(scope) => void grant(scope)}
    />
  ) : null

  return { start, isPending: busy, dialog }
}

/** Erneut versuchen für Text-KI-Aufträge: gleicher Weg wie der Start (Plan → Vorschau → Freigabe). */
export function useAiRetry() {
  const ai = useAiStart()
  const retry = (job: Job, onError?: (err: unknown) => void) =>
    ai.start({
      projectId: job.project_id ?? '',
      kind: job.kind as AiJobKind,
      params: userParams(job),
      start: (planId) => jobApi.retry(job.id, planId),
      onError,
    })
  return { retry, isPending: ai.isPending, dialog: ai.dialog }
}

