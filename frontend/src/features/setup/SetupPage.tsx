import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Cpu, Download, FlaskConical, HardDrive, RefreshCw, Server } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { jobApi, systemApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import type { CatalogModel, Job, SetupOverview } from '../../api/types'
import { InlineJob } from '../../components/jobs/JobCard'
import { WORKERS } from '../../components/layout/SystemStatusIndicator'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { ErrorBox, Notice } from '../../components/ui/ErrorBox'
import { Checkbox, Field, Select } from '../../components/ui/Field'
import { PageSpinner } from '../../components/ui/Spinner'
import { useToast } from '../../components/ui/Toast'
import { isActive, upsertJob } from '../../hooks/useJobs'
import { useLiveEvents } from '../../hooks/useLiveEvents'
import { formatBytes } from '../../lib/format'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../../components/ui/Tabs'
import { missingRequired, SETUP_TABS, tabFromHash, type SetupTab } from './setupLogic'
import { TaskAssignment } from './TaskAssignment'
import { TextAIProviders } from './TextAISection'
import { useTextAIOverview } from './textaiLabels'
import { SoundSetupSection } from './SoundSetupSection'
import { UsageSection } from './UsageSection'

const GROUP_LABEL: Record<string, string> = {
  asr: 'Transkription',
  diarization: 'Sprecheranalyse',
  tts: 'Sprachsynthese',
  llm: 'Textmodell',
}
const SETUP_KINDS = ['model_download_asr', 'model_download_tts', 'ollama_pull']
const MODE_LABEL: Record<string, string> = { local: 'Nur lokal', hybrid: 'Hybrid (lokal und extern)', external: 'Text-KI extern' }

function ModelRow({ m, checked, onChange, busy }: { m: CatalogModel; checked: boolean; onChange: (v: boolean) => void; busy: boolean }) {
  return (
    <li className="flex flex-wrap items-start gap-3 py-3" data-testid="model-row" data-key={m.key} data-installed={m.installed}>
      <Checkbox
        checked={checked}
        onCheckedChange={onChange}
        disabled={busy}
        label={<span className="sr-only">{m.label} zum Herunterladen auswählen</span>}
        className="mt-0.5"
      />
      <div className="min-w-0 flex-1 space-y-0.5">
        <p className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{m.label}</span>
          {m.installed ? <Badge tone="success">Installiert</Badge> : m.required ? <Badge tone="warning">Fehlt (Pflicht)</Badge> : <Badge>Optional</Badge>}
        </p>
        <p className="text-sm text-muted">{m.purpose}</p>
        <p className="text-xs text-subtle">
          Lizenz: {m.license} · {m.installed ? `belegt ${formatBytes(m.installed_bytes)}` : `ca. ${formatBytes(m.approx_bytes)}`} · Quelle:{' '}
          <span className="break-all">{m.source}</span>
        </p>
        {m.note ? <p className="text-xs text-subtle">{m.note}</p> : null}
      </div>
    </li>
  )
}

function ModelsSection({ setup, jobs }: { setup: SetupOverview; jobs: Job[] }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [selected, setSelected] = useState<Set<string>>(() => new Set(missingRequired(setup.models)))
  const [piper, setPiper] = useState(setup.piper_voices[0]?.id ?? '')
  const active = jobs.filter((j) => j.kind.startsWith('model_download') && isActive(j))
  const failed = jobs.filter((j) => j.kind.startsWith('model_download') && j.status === 'failed').slice(0, 2)
  const download = useMutation({
    mutationFn: () => systemApi.downloadModels([...selected], piper || null),
    onSuccess: (js) => {
      js.forEach((j) => upsertJob(qc, j))
      toast.info('Download gestartet', 'Die Modelle werden in den Modell-Cache geladen.')
      void qc.invalidateQueries({ queryKey: qk.globalJobs })
    },
  })
  const groups = useMemo(() => {
    const out = new Map<string, CatalogModel[]>()
    for (const m of setup.models) out.set(m.group, [...(out.get(m.group) ?? []), m])
    return [...out.entries()]
  }, [setup.models])
  const total = setup.models.filter((m) => selected.has(m.key) && !m.installed).reduce((n, m) => n + m.approx_bytes, 0)
  const hasPiper = setup.models.some((m) => m.key === 'tts-piper' && selected.has(m.key))
  return (
    <section className="hw-card space-y-4 p-5" aria-labelledby="models-title" data-testid="models-section">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="models-title" className="flex flex-1 items-center gap-2 font-display text-xl font-semibold">
          <Download className="size-5 text-accent-text" aria-hidden /> Modelle
        </h2>
        <span className="flex items-center gap-1.5 text-xs text-muted">
          <HardDrive className="size-3.5" aria-hidden /> Cache: {formatBytes(setup.models_dir_bytes)}
          {setup.disk_models ? ` · frei ${formatBytes(setup.disk_models.free)}` : ''}
        </span>
      </div>
      <p className="text-sm text-muted">
        Modelle werden nicht mit den Images ausgeliefert, sondern hier einmalig in den persistenten Modell-Cache geladen. Danach läuft die
        Verarbeitung ohne Internet. Größen sind ungefähre Angaben der Anbieter.
      </p>
      {groups.map(([g, models]) => (
        <div key={g}>
          <h3 className="hw-eyebrow">{GROUP_LABEL[g] ?? g}</h3>
          <ul className="divide-y divide-line">
            {models.map((m) => (
              <ModelRow
                key={m.key}
                m={m}
                busy={download.isPending || active.length > 0}
                checked={selected.has(m.key)}
                onChange={(v) =>
                  setSelected((prev) => {
                    const n = new Set(prev)
                    if (v) n.add(m.key)
                    else n.delete(m.key)
                    return n
                  })
                }
              />
            ))}
          </ul>
        </div>
      ))}
      {hasPiper && setup.piper_voices.length ? (
        <Field label="Piper-Stimme">
          {({ id }) => (
            <Select id={id} value={piper} onChange={(e) => setPiper(e.target.value)} className="max-w-sm">
              {setup.piper_voices.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label}
                  {v.installed ? ' – installiert' : ''}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button
          icon={<Download className="size-4" aria-hidden />}
          disabled={!selected.size || active.length > 0}
          loading={download.isPending}
          onClick={() => download.mutate()}
          data-testid="download-models"
        >
          Ausgewählte herunterladen
        </Button>
        {total ? <span className="text-xs text-muted">ca. {formatBytes(total)} neu</span> : null}
      </div>
      {active.map((j) => (
        <InlineJob key={j.id} job={j} />
      ))}
      {failed.map((j) => (
        <InlineJob key={j.id} job={j} />
      ))}
      {download.error ? <ErrorBox error={download.error} onRetry={() => download.mutate()} /> : null}
    </section>
  )
}

function WorkersSection() {
  const status = useQuery({ queryKey: qk.systemStatus, queryFn: systemApi.status, refetchInterval: 30_000 })
  const s = status.data
  return (
    <section className="hw-card space-y-3 p-5" aria-labelledby="workers-title" data-testid="workers-section">
      <h2 id="workers-title" className="flex items-center gap-2 font-display text-xl font-semibold">
        <Server className="size-5 text-accent-text" aria-hidden /> Server
      </h2>
      {status.error ? <ErrorBox error={status.error} compact onRetry={() => void status.refetch()} /> : null}
      {s ? (
        <>
          <ul className="space-y-2 text-sm">
            {WORKERS.map((w) => {
              const info = s.workers[w.role]
              return (
                <li key={w.role} className="flex flex-wrap items-center gap-2">
                  {info ? <CheckCircle2 className="size-4 text-success" aria-hidden /> : <AlertTriangle className="size-4 text-danger" aria-hidden />}
                  <span className="font-medium">{w.label}</span>
                  <span className="text-xs text-muted">{info ? `${info.cpu_threads} Threads` : w.fix}</span>
                </li>
              )
            })}
            <li className="flex flex-wrap items-center gap-2">
              {s.ffmpeg ? <CheckCircle2 className="size-4 text-success" aria-hidden /> : <AlertTriangle className="size-4 text-danger" aria-hidden />}
              <span className="font-medium">FFmpeg</span>
            </li>
          </ul>
          <p className="flex items-center gap-2 text-xs text-muted">
            <Cpu className="size-3.5" aria-hidden /> {s.cpu_threads} Threads je Auftrag · höchstens {s.heavy_slots.limit} rechenintensiver Auftrag
            gleichzeitig · Version {s.version}
          </p>
          <p className="flex items-center gap-2 text-xs text-muted">
            <HardDrive className="size-3.5" aria-hidden /> Daten: {formatBytes(s.disk.free)} frei von {formatBytes(s.disk.total)}
          </p>
          {s.test_mode_mismatch.length ? (
            <Notice tone="danger" title="Testmodus uneinheitlich">
              {s.test_mode_mismatch.join(', ')} laufen in einem anderen Modus als die API. Alle Container mit derselben Einstellung starten.
            </Notice>
          ) : null}
        </>
      ) : null}
    </section>
  )
}

export default function SetupPage() {
  const qc = useQueryClient()
  useLiveEvents(null)
  const setup = useQuery({ queryKey: qk.setup, queryFn: systemApi.setup })
  const textai = useTextAIOverview()
  const location = useLocation()
  const navigate = useNavigate()
  const tab = tabFromHash(location.hash)
  const selectTab = (t: SetupTab) => void navigate({ hash: t === 'system' ? '' : `#${t}` }, { replace: true })
  const jobsQ = useQuery({
    queryKey: qk.globalJobs,
    queryFn: () => jobApi.list(null, { limit: 30 }),
    refetchInterval: (q) => ((q.state.data ?? []).some((j) => SETUP_KINDS.includes(j.kind) && isActive(j)) ? 3000 : false),
  })
  const jobs = (jobsQ.data ?? []).filter((j) => SETUP_KINDS.includes(j.kind))
  const anyActive = jobs.some(isActive)
  useEffect(() => {
    if (!anyActive) void qc.invalidateQueries({ queryKey: qk.setup })
  }, [anyActive, qc])
  useEffect(() => {
    document.title = 'Einrichtung – Hörwerk Studio'
    return () => {
      document.title = 'Hörwerk Studio'
    }
  }, [])

  if (setup.isPending) return <PageSpinner />
  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-8 md:px-8">
      <header className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="hw-eyebrow">System</p>
          <h1 className="font-display text-3xl font-semibold">Einrichtung</h1>
          <p className="mt-1 max-w-3xl text-sm text-muted">
            Prüfe die Voraussetzungen, lade die Audiomodelle in den lokalen Cache und richte die Text-KI ein. Audio (Transkription,
            Sprecheranalyse, Sprachsynthese) wird immer auf diesem Server verarbeitet; ob Text-Aufgaben extern laufen dürfen, legst du unter
            „KI-Anbieter“ fest.
          </p>
        </div>
        <Button variant="ghost" icon={<RefreshCw className="size-4" aria-hidden />} onClick={() => void setup.refetch()} loading={setup.isFetching}>
          Neu prüfen
        </Button>
      </header>
      {setup.error ? <ErrorBox error={setup.error} onRetry={() => void setup.refetch()} /> : null}
      {setup.data ? (
        <>
          {setup.data.test_mode ? (
            <Notice tone="warning" icon={<FlaskConical className="size-4" aria-hidden />} title="Testmodus aktiv">
              Transkription, Sprecheranalyse und Sprachsynthese verwenden deterministische Test-Engines. Für den echten Betrieb
              HOERWERK_TEST_MODE=false setzen.
            </Notice>
          ) : null}
          <section aria-labelledby="prereq-title" data-testid="prerequisites">
            <h2 id="prereq-title" className="sr-only">
              Voraussetzungen
            </h2>
            {setup.data.prerequisites.length ? (
              <Notice tone="warning" title="Noch nicht einsatzbereit">
                <ul className="space-y-1">
                  {setup.data.prerequisites.map((p) => (
                    <li key={p.what}>
                      <span className="font-medium">{p.what}</span> – {p.fix}
                    </li>
                  ))}
                </ul>
              </Notice>
            ) : (
              <Notice tone="success" icon={<CheckCircle2 className="size-4" aria-hidden />} title="Alle Voraussetzungen erfüllt">
                Audio wird auf diesem Server verarbeitet. Text-KI: {MODE_LABEL[setup.data.text_ai?.mode ?? 'local']}.
              </Notice>
            )}
            {setup.data.warnings?.length ? (
              <Notice tone="info" title="Hinweise (blockieren andere Schritte nicht)" className="mt-3">
                <ul className="space-y-1" data-testid="setup-warnings">
                  {setup.data.warnings.map((w) => (
                    <li key={w.what}>
                      <span className="font-medium">{w.what}</span>
                      {w.fix ? ` – ${w.fix}` : ''}
                    </li>
                  ))}
                </ul>
              </Notice>
            ) : null}
          </section>
          <Tabs value={tab} onValueChange={(v) => selectTab(v as SetupTab)}>
            <TabsList label="Bereiche der Einrichtung">
              {SETUP_TABS.map((t) => (
                <TabsTrigger key={t.id} value={t.id} testId={`setup-tab-${t.id}`}>
                  {t.label}
                </TabsTrigger>
              ))}
            </TabsList>
            <TabsContent value="system" className="space-y-6 pt-5">
              <WorkersSection />
              <ModelsSection setup={setup.data} jobs={jobs} />
            </TabsContent>
            <TabsContent value="ki-anbieter" className="space-y-6 pt-5">
              {textai.error ? <ErrorBox error={textai.error} onRetry={() => void textai.refetch()} /> : null}
              {textai.data ? <TextAIProviders ov={textai.data} jobs={jobs} /> : textai.isPending ? <PageSpinner /> : null}
            </TabsContent>
            <TabsContent value="ki-aufgaben" className="space-y-6 pt-5">
              {textai.error ? <ErrorBox error={textai.error} onRetry={() => void textai.refetch()} /> : null}
              {textai.data ? <TaskAssignment ov={textai.data} /> : textai.isPending ? <PageSpinner /> : null}
            </TabsContent>
            <TabsContent value="ki-verbrauch" className="space-y-6 pt-5">
              <UsageSection />
            </TabsContent>
            <TabsContent value="soundstudio" className="space-y-6 pt-5">
              <SoundSetupSection />
            </TabsContent>
          </Tabs>
        </>
      ) : null}
    </div>
  )
}
