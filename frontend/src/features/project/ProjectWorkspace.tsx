import { useQuery } from '@tanstack/react-query'
import { BrainCircuit, ChevronLeft, ListOrdered, PanelRight, Radio, WifiOff } from 'lucide-react'
import { lazy, Suspense, useEffect, useState } from 'react'
import { Link, Navigate, useParams, useSearchParams } from 'react-router'
import { isApiError } from '../../api/client'
import { projectApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import { JobList } from '../../components/jobs/JobList'
import { Button } from '../../components/ui/Button'
import { Sheet } from '../../components/ui/Dialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { PageSpinner } from '../../components/ui/Spinner'
import { useProjectJobs } from '../../hooks/useJobs'
import { useLiveEvents } from '../../hooks/useLiveEvents'
import { useMediaQuery } from '../../hooks/useMediaQuery'
import { SaveProvider } from '../../hooks/useSave'
import type { LiveMode } from '../../lib/live'
import { cn } from '../../lib/cn'
import { StepRail } from './StepRail'
import { parseStepParam, stepDef, stepPath } from './steps'
import { ToolSlotProvider, ToolSlotTarget } from './ToolSlot'
import type { StepProps } from './stepProps'

const steps: Record<number, React.LazyExoticComponent<(p: StepProps) => React.ReactNode>> = {
  1: lazy(() => import('../steps/sources/SourcesStep')),
  2: lazy(() => import('../steps/transcript/TranscriptStep')),
  3: lazy(() => import('../steps/speakers/SpeakersStep')),
  4: lazy(() => import('../steps/voices/VoicesStep')),
  5: lazy(() => import('../steps/script/ScriptStep')),
  6: lazy(() => import('../steps/sound/SoundStep')),
  7: lazy(() => import('../steps/production/ProductionStep')),
}

function LiveIndicator({ mode }: { mode: LiveMode }) {
  const map: Record<LiveMode, { label: string; cls: string; help: string }> = {
    live: { label: 'Live verbunden', cls: 'text-success', help: 'Fortschritt wird sofort aktualisiert.' },
    connecting: { label: 'Verbinde …', cls: 'text-muted', help: 'Live-Verbindung wird aufgebaut.' },
    polling: {
      label: 'Abfrage alle 3 s',
      cls: 'text-warning',
      help: 'Live-Verbindung gestört – Stand wird regelmäßig abgefragt.',
    },
    offline: { label: 'Keine Verbindung', cls: 'text-danger', help: 'Server nicht erreichbar. Es wird weiter versucht.' },
    stopped: { label: 'Getrennt', cls: 'text-muted', help: '' },
  }
  const m = map[mode]
  return (
    <p className={cn('flex items-center gap-1.5 text-xs font-medium', m.cls)} title={m.help} data-testid="live-indicator" data-mode={mode}>
      {mode === 'offline' ? <WifiOff className="size-3.5" aria-hidden /> : <Radio className="size-3.5" aria-hidden />}
      {m.label}
    </p>
  )
}

function ToolPanel({ projectId, mode }: { projectId: string; mode: LiveMode }) {
  const jobs = useProjectJobs(projectId)
  return (
    <div className="space-y-6 p-4">
      <section aria-labelledby="tools-jobs">
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 id="tools-jobs" className="font-display text-base font-semibold">
            Aufträge
          </h2>
          <LiveIndicator mode={mode} />
        </div>
        {jobs.error ? <ErrorBox error={jobs.error} compact onRetry={() => void jobs.refetch()} /> : null}
        <JobList jobs={jobs.data} loading={jobs.isPending} />
      </section>
      <section aria-labelledby="tools-ki">
        <h2 id="tools-ki" className="mb-2 font-display text-base font-semibold">
          Text-KI
        </h2>
        <Link
          to={`/projekte/${encodeURIComponent(projectId)}/ki`}
          className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface-2 px-3 py-1.5 text-sm font-medium hover:bg-surface-3"
          data-testid="open-project-ki"
        >
          <BrainCircuit className="size-4" aria-hidden /> KI-Einstellungen des Projekts
        </Link>
        <p className="mt-1.5 text-xs text-muted">Ziel je Aufgabe, Datenumfang, Kostenlimit, Freigaben und Widerruf.</p>
      </section>
      <ToolSlotTarget />
    </div>
  )
}

export default function ProjectWorkspace() {
  const { projectId = '', step = 'quellen' } = useParams()
  const parsed = parseStepParam(step)
  const n = parsed?.n ?? 1
  const valid = parsed !== null && !parsed.legacy
  const mode = useLiveEvents(projectId)
  const isLg = useMediaQuery('(min-width: 1024px)')
  const [params] = useSearchParams()
  // Der Sprecher-Editor braucht Breite: Werkzeuge liegen dort bis zu sehr breiten Bildschirmen in der Schublade
  const editing = n === 3 && params.get('ansicht') === 'zeitleiste'
  const isXl = useMediaQuery(editing ? '(min-width: 1800px)' : '(min-width: 1280px)')
  const [railOpen, setRailOpen] = useState(false)
  const [toolsOpen, setToolsOpen] = useState(false)
  const project = useQuery({ queryKey: qk.project(projectId), queryFn: () => projectApi.get(projectId), enabled: valid })
  const stepsQ = useQuery({ queryKey: qk.steps(projectId), queryFn: () => projectApi.steps(projectId), enabled: valid })
  const stepTitle = stepDef(n).title
  const projectTitle = project.data?.title
  useEffect(() => {
    if (projectTitle) document.title = `${stepTitle} · ${projectTitle} – Hörwerk Studio`
    return () => {
      document.title = 'Hörwerk Studio'
    }
  }, [projectTitle, stepTitle])

  // Altformat (Zahlen) und unbekannte Schritte auf die Schlüssel-Adresse umleiten
  if (!valid) return <Navigate to={stepPath(projectId, parsed?.n ?? 1)} replace />
  if (project.error) {
    return (
      <div className="mx-auto max-w-2xl p-6">
        {isApiError(project.error, 404) ? (
          <EmptyState
            title="Projekt nicht gefunden"
            action={
              <Link to="/projekte" className="font-medium text-accent-text hover:underline">
                Zur Projektübersicht
              </Link>
            }
          >
            Das Projekt wurde gelöscht oder die Adresse ist falsch.
          </EmptyState>
        ) : (
          <ErrorBox error={project.error} onRetry={() => void project.refetch()} />
        )}
      </div>
    )
  }
  const StepView = steps[n]
  const info = stepsQ.data?.find((s) => s.n === n)
  const rail = <StepRail projectId={projectId} steps={stepsQ.data} current={n} onNavigate={() => setRailOpen(false)} />
  const tools = <ToolPanel projectId={projectId} mode={mode} />
  return (
    <SaveProvider key={projectId}>
      <ToolSlotProvider>
        <div className="flex h-full min-h-0">
          {isLg ? (
            <aside className="hw-scroll w-72 shrink-0 overflow-y-auto border-r border-line bg-surface-1/60" aria-label="Schritte">
              <div className="border-b border-line px-4 py-3">
                <Link to="/projekte" className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-fg">
                  <ChevronLeft className="size-3.5" aria-hidden /> Alle Projekte
                </Link>
                <p className="mt-1 line-clamp-2 font-display text-lg font-semibold" data-testid="project-title">
                  {project.data?.title ?? '…'}
                </p>
              </div>
              {rail}
            </aside>
          ) : (
            <Sheet open={railOpen} onOpenChange={setRailOpen} side="left" title="Schritte" testId="steps-drawer">
              <div className="border-b border-line px-4 py-3">
                <p className="font-display text-base font-semibold">{project.data?.title}</p>
              </div>
              {rail}
            </Sheet>
          )}
          <main className="hw-scroll min-w-0 flex-1 overflow-y-auto" aria-label={`Schritt ${n}`}>
            {!isXl ? (
              <div className="sticky top-0 z-20 flex items-center gap-2 border-b border-line bg-bg/95 px-3 py-2 backdrop-blur">
                {!isLg ? (
                  <Button size="sm" variant="secondary" icon={<ListOrdered className="size-4" aria-hidden />} onClick={() => setRailOpen(true)} data-testid="open-steps">
                    Schritte
                  </Button>
                ) : null}
                <p className="min-w-0 flex-1 truncate text-sm font-semibold">
                  {!isLg ? (
                    <>
                      <span className="text-muted">{String(n).padStart(2, '0')} · </span>
                      {stepDef(n).title}
                    </>
                  ) : (
                    project.data?.title
                  )}
                </p>
                <Button size="sm" variant="secondary" icon={<PanelRight className="size-4" aria-hidden />} onClick={() => setToolsOpen(true)} data-testid="open-tools">
                  Werkzeuge
                </Button>
              </div>
            ) : null}
            <div className={cn('mx-auto px-4 py-6 md:px-8', editing ? 'max-w-[1800px]' : 'max-w-[1200px]')}>
              {project.data ? (
                <Suspense fallback={<PageSpinner />}>
                  <StepView key={n} projectId={projectId} project={project.data} step={info} steps={stepsQ.data ?? []} />
                </Suspense>
              ) : (
                <PageSpinner />
              )}
            </div>
          </main>
          {isXl ? (
            <aside className="hw-scroll w-[340px] shrink-0 overflow-y-auto border-l border-line bg-surface-1/60" aria-label="Werkzeuge und Aufträge">
              {tools}
            </aside>
          ) : (
            <Sheet open={toolsOpen} onOpenChange={setToolsOpen} side="right" title="Werkzeuge" testId="tools-drawer">
              {tools}
            </Sheet>
          )}
        </div>
      </ToolSlotProvider>
    </SaveProvider>
  )
}
