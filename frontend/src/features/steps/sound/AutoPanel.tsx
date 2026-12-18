import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Globe2, ListChecks, RefreshCw, Search, Sparkles, WifiOff } from 'lucide-react'
import { useState } from 'react'
import { designParams, soundApi, type AnalyzeBody, type PlanDetail, type SoundOverview } from '../../../api/sound'
import type { Job } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { AiTargetLine } from '../../../components/textai/AiStart'
import { useAiStart } from '../../../components/textai/useAiStart'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Segmented } from '../../../components/ui/Field'
import { ProgressBar } from '../../../components/ui/ProgressBar'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useProjectJobs } from '../../../hooks/useJobs'
import { plural } from '../../../lib/format'
import { AUTOMATION_LABEL, PLAN_STATUS_LABEL, PLAN_STATUS_TONE, analysisProgress } from './soundLogic'

type Method = AnalyzeBody['method']

const METHOD_OPTIONS: { value: Method; label: string }[] = [
  { value: 'ai', label: 'Mit Text-KI' },
  { value: 'directions', label: 'Nur aus Regieanweisungen' },
]

/** Automatik: Analyse, Suche und (je nach Stufe) Übernahme – Fortschritt und Stand auf einen Blick. */
export function AutoPanel({ projectId, overview, plan }: { projectId: string; overview: SoundOverview; plan: PlanDetail | null }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [method, setMethod] = useState<Method>('ai')
  const [confirmAll, setConfirmAll] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const ai = useAiStart()
  const jobs = useProjectJobs(projectId)
  const soundJobs = (jobs.data ?? []).filter((j) => j.kind.startsWith('sound_') && isActive(j))
  const failed = (jobs.data ?? []).find((j) => j.kind.startsWith('sound_') && j.status === 'failed')
  const busy = soundJobs.length > 0
  const versionId = overview.version?.id ?? ''
  const progress = plan ? analysisProgress(plan.scenes) : { done: 0, total: 0 }
  const needsAnalysis = !plan || progress.done < progress.total
  const s = overview.settings

  const started = (job: Job, msg: string) => {
    upsertJob(qc, job)
    void qc.invalidateQueries({ queryKey: ['p', projectId] })
    toast.success(msg)
  }

  /** Analyse starten – mit Text-KI über Plan → Übertragungsvorschau → Freigabe. */
  const analyze = (body: AnalyzeBody, auto: boolean) => {
    setError(null)
    const call = (planId: string | null) =>
      auto ? soundApi.autopilot(projectId, body, planId).then((r) => r.job) : soundApi.analyze(projectId, body, planId)
    const msg = auto ? 'Automatische Vertonung gestartet' : 'Analyse gestartet'
    if (body.method === 'ai') {
      return ai.start({
        projectId,
        kind: 'sound_design',
        params: designParams(body),
        start: call,
        onStarted: () => toast.success(msg),
        onError: setError,
      })
    }
    return call(null).then((job) => started(job, msg), setError)
  }

  const autopilot = useMutation({
    mutationFn: async () => {
      setError(null)
      if (needsAnalysis) return analyze({ version_id: versionId, method, only_missing: true }, true)
      // Alles analysiert: direkt suchen (und je nach Stufe übernehmen) – keine Text-KI beteiligt
      const r = await soundApi.autopilot(projectId, { version_id: versionId, method, only_missing: true })
      started(r.job, 'Geräuschsuche gestartet')
    },
    onError: setError,
  })
  const search = useMutation({
    mutationFn: () => soundApi.searchPlan(plan!.id, { online: true }),
    onSuccess: (job) => started(job, 'Geräuschsuche gestartet'),
    onError: setError,
  })
  const ensure = useMutation({
    mutationFn: () => soundApi.ensurePlan(projectId, versionId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      toast.success('Leerer Vertonungsplan angelegt')
    },
    onError: setError,
  })

  const counts = plan?.counts ?? {}
  const active = (plan?.events ?? []).filter((e) => e.state !== 'discarded').length
  return (
    <section className="hw-card space-y-4 p-4 md:p-5" aria-labelledby="sound-auto" data-testid="sound-auto">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        <div className="min-w-[min(100%,16rem)] flex-1">
          <h2 id="sound-auto" className="font-display text-lg font-semibold">
            Automatik
          </h2>
          <p className="mt-0.5 text-sm text-muted">
            Skriptfassung {overview.version?.number} · Stufe „{AUTOMATION_LABEL[s.automation]}“ ·{' '}
            {overview.intensities.find((i) => i.id === s.intensity)?.label ?? s.intensity}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {plan ? (
              <Badge tone={PLAN_STATUS_TONE[plan.status]}>
                Plan {plan.number}: {PLAN_STATUS_LABEL[plan.status]}
              </Badge>
            ) : (
              <Badge>Noch kein Plan</Badge>
            )}
            {plan ? <Badge tone="info">{plural(active, 'Ereignis', 'Ereignisse')}</Badge> : null}
            {counts.assigned ? <Badge tone="success">{counts.assigned} zugewiesen</Badge> : null}
            {plan?.stale ? <Badge tone="warning">{plan.stale} veraltet</Badge> : null}
            <OnlineBadge overview={overview} />
          </div>
        </div>
        <div className="flex flex-col items-stretch gap-2 sm:items-end">
          <Segmented label="Analyseverfahren" size="sm" value={method} options={METHOD_OPTIONS} onChange={setMethod} />
          <Button
            variant="primary"
            size="lg"
            icon={<Sparkles className="size-4" aria-hidden />}
            loading={autopilot.isPending || ai.isPending}
            disabled={busy || !versionId}
            onClick={() => autopilot.mutate()}
            data-testid="sound-autopilot"
          >
            Hörspiel automatisch vertonen
          </Button>
          {method === 'ai' && needsAnalysis && versionId ? (
            <AiTargetLine
              projectId={projectId}
              kind="sound_design"
              params={designParams({ version_id: versionId, method, only_missing: true })}
              className="max-w-xs sm:text-right"
            />
          ) : null}
        </div>
      </div>

      {plan && progress.total ? (
        <div>
          <div className="mb-1 flex justify-between text-xs text-muted">
            <span>Analysierte Szenen</span>
            <span data-testid="analysis-progress">
              {progress.done} von {progress.total}
            </span>
          </div>
          <ProgressBar value={progress.total ? (progress.done / progress.total) * 100 : 0} label="Analysierte Szenen" />
        </div>
      ) : null}

      {soundJobs.map((j) => (
        <InlineJob key={j.id} job={j} />
      ))}
      {failed && !busy ? <InlineJob job={failed} /> : null}

      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          icon={<ListChecks className="size-3.5" aria-hidden />}
          disabled={busy || !needsAnalysis}
          onClick={() => void analyze({ version_id: versionId, method, only_missing: true }, false)}
          data-testid="analyze-missing"
        >
          Fehlende Szenen analysieren
        </Button>
        <Button size="sm" icon={<RefreshCw className="size-3.5" aria-hidden />} disabled={busy || !plan} onClick={() => setConfirmAll(true)}>
          Alle Szenen neu analysieren
        </Button>
        <Button
          size="sm"
          icon={<Search className="size-3.5" aria-hidden />}
          disabled={busy || !plan || !active}
          loading={search.isPending}
          onClick={() => search.mutate()}
          data-testid="search-all"
        >
          Geräusche suchen
        </Button>
        {!plan ? (
          <Button size="sm" variant="ghost" loading={ensure.isPending} onClick={() => ensure.mutate()} data-testid="ensure-plan">
            Leeren Plan anlegen (manuell)
          </Button>
        ) : null}
      </div>
      <p className="text-xs text-subtle">
        Die Automatik umgeht keine Kontrollen: Online-Suchen nur mit Freigabe, Lizenzen nach Projektrichtlinie, und die
        Freigabe des Plans bleibt immer bei dir. Manuelle und bestätigte Ereignisse werden bei einer Neuanalyse nie
        überschrieben.
      </p>
      {error ? <ErrorBox error={error} compact /> : null}
      {ai.dialog}
      <ConfirmDialog
        open={confirmAll}
        onOpenChange={setConfirmAll}
        title="Alle Szenen neu analysieren?"
        confirmLabel="Neu analysieren"
        onConfirm={() => analyze({ version_id: versionId, method, only_missing: false }, false)}
      >
        Nicht bestätigte KI-Vorschläge werden ersetzt. Von dir bearbeitete, bestätigte und verworfene Ereignisse bleiben
        unverändert erhalten.
      </ConfirmDialog>
    </section>
  )
}

function OnlineBadge({ overview }: { overview: SoundOverview }) {
  const o = overview.online
  if (o.allowed) {
    return (
      <Badge tone="accent" icon={<Globe2 className="size-3" aria-hidden />} title={o.providers.map((p) => p.label).join(', ')}>
        Online-Suche freigegeben
      </Badge>
    )
  }
  return (
    <Badge icon={<WifiOff className="size-3" aria-hidden />} title={o.reason} wrap>
      <span data-testid="online-state">Nur lokal{o.reason ? ` – ${o.reason}` : ''}</span>
    </Badge>
  )
}
