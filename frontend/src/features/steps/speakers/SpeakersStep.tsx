import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, AudioLines, Info, PencilLine, RefreshCw, Undo2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { sourceApi, speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { DiarizeOptions } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Spinner } from '../../../components/ui/Spinner'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../../../components/ui/Tabs'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useJobsOfKind } from '../../../hooks/useJobs'
import { formatNumber, plural } from '../../../lib/format'
import { StepHeader } from '../../project/StepHeader'
import type { StepProps } from '../../project/stepProps'
import { stepPath } from '../../project/steps'
import { ToolPortal } from '../../project/ToolSlot'
import { AnalysisFields, RediarizeDialog, SourceList } from './AnalysisPanel'
import { CastOverview } from './CastOverview'
import { CompareDialog } from './CompareDialog'
import { ReviewQueue } from './ReviewQueue'
import { RolesSection } from './RolesSection'
import { SpeakerCard, SpeakerSegmentsDialog } from './SpeakerCard'
import { SpeakerEditor } from './editor/SpeakerEditor'
import { urgentCount } from './speakerLogic'
import { useAnalysisForm } from './useAnalysisForm'
import { useSpeakerActions } from './useSpeakerActions'

const VIEWS = ['pruefen', 'sprecher', 'zeitleiste', 'besetzung'] as const
type View = (typeof VIEWS)[number]

function Glossary() {
  return (
    <section className="space-y-3 rounded-xl border border-line bg-surface-1 p-4 text-sm" aria-labelledby="glossar-title">
      <h3 id="glossar-title" className="flex items-center gap-2 font-semibold">
        <Info className="size-4 text-info" aria-hidden /> Begriffe
      </h3>
      <dl className="space-y-2">
        <div>
          <dt className="font-semibold">Sprecher</dt>
          <dd className="text-muted">Eine tatsächlich hörbare Person in der Aufnahme – von Hand angelegt oder automatisch erkannt.</dd>
        </div>
        <div>
          <dt className="font-semibold">Rolle / Figur</dt>
          <dd className="text-muted">Eine Figur der Geschichte (oder der Erzähler). Ein Sprecher kann mehrere Figuren sprechen.</dd>
        </div>
        <div>
          <dt className="font-semibold">Ausgabestimme</dt>
          <dd className="text-muted">Die synthetische Stimme, die einer Rolle in Schritt 4 zugewiesen wird.</dd>
        </div>
      </dl>
    </section>
  )
}

export default function SpeakersStep({ projectId, step, project }: StepProps) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const toast = useToast()
  const overview = useQuery({ queryKey: qk.speakers(projectId), queryFn: () => speakerApi.overview(projectId) })
  const sources = useQuery({ queryKey: qk.sources(projectId), queryFn: () => sourceApi.list(projectId) })
  // Stand des Editors: Fortschritt je Folge, Modus, Abschlussprüfung (dieselben Gründe wie auf dem Server)
  const editor = useQuery({ queryKey: qk.speakerEditor(projectId), queryFn: () => speakerApi.editor(projectId) })
  const diarizeJob = useJobsOfKind(projectId, 'diarize')
  const suggestJob = useJobsOfKind(projectId, 'suggest_roles')
  const [rediarize, setRediarize] = useState(false)
  const speakers = useMemo(() => overview.data?.speakers ?? [], [overview.data])
  const roles = useMemo(() => overview.data?.roles ?? [], [overview.data])
  const byId = useMemo(() => new Map(speakers.map((s) => [s.id, s])), [speakers])
  const sourceById = useMemo(() => new Map((sources.data?.sources ?? []).map((s) => [s.id, s])), [sources.data])
  const diarizing = isActive(diarizeJob.active)
  const review = useQuery({
    queryKey: qk.speakerReview(projectId),
    queryFn: () => speakerApi.review(projectId),
    enabled: speakers.length > 0,
  })
  const items = useMemo(() => review.data?.items ?? [], [review.data])
  const urgent = urgentCount(items)
  const profileJob = useJobsOfKind(projectId, 'speaker_profiles')
  const { undo } = useSpeakerActions(projectId)
  const form = useAnalysisForm(overview.data?.analysis)

  // Ansicht: solange der Nutzer nicht wählt, zuerst Wichtiges prüfen – sonst die Sprecherliste, bei reiner
  // Handarbeit der Editor
  const analyzed = overview.data?.sources.some((x) => x.analyzed) ?? false
  // Die gewählte Ansicht und Folge stehen in der Adresse und überstehen so ein Neuladen
  const [params, setParams] = useSearchParams()
  const picked = VIEWS.find((v) => v === params.get('ansicht')) ?? null
  const pickedSource = params.get('folge')
  const [focusAt, setFocusAt] = useState<number | null>(null)
  const show = (v: View, source?: string, at: number | null = null) => {
    setFocusAt(at)
    setParams(
      (prev) => {
        const n = new URLSearchParams(prev)
        n.set('ansicht', v)
        if (source) n.set('folge', source)
        return n
      },
      { replace: true },
    )
  }
  const [initial, setInitial] = useState<View | null>(null)
  if (!initial && review.data && speakers.length) setInitial(urgent ? 'pruefen' : analyzed ? 'sprecher' : 'zeitleiste')
  const view: View = picked ?? initial ?? 'sprecher'
  const [pair, setPair] = useState<{ a: string; b: string; item?: string } | null>(null)
  const [splitting, setSplitting] = useState<string | null>(null)
  const pairs = items.filter((x) => (x.kind === 'duplicate' || x.kind === 'cross') && x.speaker_ids.length === 2)
  const matchOf = (id: string | undefined) => overview.data?.matches.find((m) => m.id === pairs.find((x) => x.id === id)?.match_id)
  // Nach einer Entscheidung direkt zum nächsten noch offenen Paar (ohne die beiden eben behandelten)
  const nextPair = () => {
    const i = pairs.findIndex((x) => x.id === pair?.item)
    const n =
      i < 0
        ? undefined
        : pairs.slice(i + 1).find((x) => (x.status ?? 'pending') === 'pending' && !x.speaker_ids.some((s) => s === pair?.a || s === pair?.b))
    setPair(n ? { a: n.speaker_ids[0], b: n.speaker_ids[1], item: n.id } : null)
  }
  const pairA = pair ? byId.get(pair.a) : undefined
  const pairB = pair ? byId.get(pair.b) : undefined
  const split = splitting ? byId.get(splitting) : undefined

  const diarize = useMutation({
    mutationFn: ({ force, options }: { force: boolean; options: DiarizeOptions }) => speakerApi.diarize(projectId, force, options),
    onSuccess: (job) => {
      upsertJob(qc, job)
      void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
    },
  })
  const confirm = useMutation({
    mutationFn: (acknowledge: boolean) => speakerApi.confirm(projectId, acknowledge),
    onSuccess: () => {
      toast.success('Sprecher bestätigt', 'Weiter im Stimmenstudio.')
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      navigate(stepPath(projectId, 4))
    },
  })

  const check = editor.data?.confirmation
  /** Es gibt etwas zu bearbeiten, oder der Nutzer hat den Editor gewählt */
  const working = speakers.length > 0 || picked !== null
  const blockReason = check?.blockers.length ? check.blockers.join(' ') : null
  const open = check?.open.segments ?? 0
  const [askOpen, setAskOpen] = useState(false)
  const confirmed = !!project.speakers_confirmed_at && step?.status !== 'veraltet'

  const primary = (
    <div className="flex flex-wrap gap-2 sm:justify-end">
      {confirmed ? (
        <Button variant="secondary" size="lg" iconRight={<ArrowRight className="size-4" aria-hidden />} onClick={() => navigate(stepPath(projectId, 4))}>
          Zum Stimmenstudio
        </Button>
      ) : null}
      <Button
        variant={confirmed ? 'secondary' : 'primary'}
        size="lg"
        disabled={!check || !!blockReason || diarizing}
        loading={confirm.isPending}
        onClick={() => (open ? setAskOpen(true) : confirm.mutate(false))}
        iconRight={confirmed ? undefined : <ArrowRight className="size-4" aria-hidden />}
      >
        {confirmed ? 'Erneut bestätigen' : 'Sprecher bestätigen'}
      </Button>
    </div>
  )

  return (
    <div className="space-y-8">
      <StepHeader n={3} info={step} projectId={projectId} actions={primary}>
        Lege fest, wer wann spricht: von Hand auf der Zeitleiste oder mit automatischer Erkennung als Vorschlag, den du korrigierst. Beides lässt
        sich jederzeit mischen.
      </StepHeader>
      <ToolPortal>
        <Glossary />
      </ToolPortal>
      {blockReason && (speakers.length || roles.length) ? (
        <p className="text-sm text-muted" data-testid="block-reason">
          {blockReason}
        </p>
      ) : null}
      {!blockReason && open ? (
        <p className="text-sm text-muted" data-testid="open-passages">
          {plural(open, 'Abschnitt ist', 'Abschnitte sind')} noch offen:{' '}
          {check?.sources.map((x, i) => (
            <span key={x.id}>
              {i ? ', ' : ''}
              <button type="button" className="underline underline-offset-2 hover:text-fg" onClick={() => show('zeitleiste', x.id)}>
                {x.name} ({x.open})
              </button>
            </span>
          ))}
        </p>
      ) : null}
      {confirm.error ? <ErrorBox error={confirm.error} onRetry={() => confirm.mutate(false)} /> : null}
      <ConfirmDialog
        open={askOpen}
        onOpenChange={setAskOpen}
        title="Offene Abschnitte so lassen?"
        confirmLabel="Offen lassen und bestätigen"
        cancelLabel="Weiter zuordnen"
        testId="confirm-open"
        onConfirm={() => confirm.mutateAsync(true)}
      >
        <p>
          {plural(open, 'Abschnitt hat', 'Abschnitte haben')} noch keinen eindeutigen Sprecher oder keine eindeutige Rolle
          {check?.open.unclear_role ? ` – davon ${formatNumber(check.open.unclear_role)}, weil der Sprecher mehrere Rollen hat` : ''}.
        </p>
        <p>Du kannst trotzdem fortfahren. Beim Skriptimport wird nichts geraten: Dort fragt Hörwerk bei unklaren Rollen noch einmal nach.</p>
      </ConfirmDialog>
      {diarizeJob.active ? <InlineJob job={diarizeJob.active} /> : null}
      {diarizeJob.latest?.status === 'failed' && !diarizeJob.active ? <InlineJob job={diarizeJob.latest} /> : null}
      {diarize.error ? <ErrorBox error={diarize.error} /> : null}
      <InlineJob job={profileJob.active} />

      {overview.isPending ? <Spinner label="Sprecher werden geladen …" /> : null}
      {overview.error ? <ErrorBox error={overview.error} onRetry={() => void overview.refetch()} /> : null}

      {editor.error ? <ErrorBox error={editor.error} onRetry={() => void editor.refetch()} /> : null}

      {overview.data && !working ? (
        <section aria-labelledby="start-title" className="space-y-4" data-testid="speaker-start">
          <h2 id="start-title" className="font-display text-xl font-semibold">
            Noch keine Sprecher zugeordnet
          </h2>
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="hw-card flex flex-col gap-3 p-5">
              <h3 className="flex items-center gap-2 text-lg font-semibold">
                <PencilLine className="size-5 text-accent-text" aria-hidden /> Manuell zuordnen
              </h3>
              <p className="flex-1 text-sm text-muted">
                Anhören, auf der Zeitleiste markieren, Sprecher und Rolle vergeben – und weiter zur nächsten Stelle. Braucht nur ein Transkript, kein
                zusätzliches Modell.
              </p>
              <Button variant="primary" className="self-start" onClick={() => show('zeitleiste')} data-testid="start-manual">
                Manuell zuordnen
              </Button>
            </div>
            <div className="hw-card flex flex-col gap-3 p-5">
              <h3 className="flex items-center gap-2 text-lg font-semibold">
                <AudioLines className="size-5 text-accent-text" aria-hidden /> Automatisch erkennen
              </h3>
              <p className="text-sm text-muted">Hörwerk schlägt vor, wer wann spricht. Die Vorschläge korrigierst du im selben Editor.</p>
              <AnalysisFields form={form} analysis={overview.data.analysis} />
              <Button
                variant="primary"
                className="self-start"
                loading={diarize.isPending}
                disabled={!form.options || diarizing}
                onClick={() => form.options && diarize.mutate({ force: false, options: form.options })}
                data-testid="start-automatic"
              >
                Sprecher erkennen
              </Button>
            </div>
          </div>
        </section>
      ) : null}

      {overview.data && working ? (
        <>
          <section aria-label="Überblick" className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="min-w-0 flex-1 basis-60 text-sm" data-testid="speaker-summary">
                <strong>{plural(speakers.length, 'Sprecher', 'Sprecher')}</strong>, {plural(roles.length, 'Rolle', 'Rollen')}
                {analyzed ? `, ${speakers.filter((s) => s.verified).length} geprüft` : ''}
                {items.length ? `, ${plural(items.length, 'offene Prüfung', 'offene Prüfungen')}` : ''}
              </p>
              {overview.data.undo && view !== 'zeitleiste' ? (
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Undo2 className="size-3.5" aria-hidden />}
                  loading={undo.isPending}
                  disabled={diarizing}
                  onClick={() => undo.mutate(overview.data.undo?.id)}
                  title={overview.data.undo.label}
                  data-testid="speaker-undo"
                >
                  Rückgängig: <span className="max-w-48 truncate">{overview.data.undo.label}</span>
                </Button>
              ) : null}
              {view !== 'zeitleiste' ? (
                <Button size="sm" variant="secondary" icon={<PencilLine className="size-3.5" aria-hidden />} onClick={() => show('zeitleiste')}>
                  Manuell zuordnen
                </Button>
              ) : null}
              <Button size="sm" variant="secondary" icon={<RefreshCw className="size-3.5" aria-hidden />} disabled={diarizing} onClick={() => setRediarize(true)}>
                {analyzed ? 'Neu erkennen' : 'Automatisch erkennen'}
              </Button>
            </div>
            <SourceList projectId={projectId} sources={overview.data.sources} sourceById={sourceById} analysis={overview.data.analysis} />
          </section>

          <Tabs value={view} onValueChange={(v) => show(v as View)}>
            <TabsList label="Ansichten">
              <TabsTrigger value="pruefen" testId="tab-pruefen">
                Prüfen {items.length ? <Badge tone={urgent ? 'warning' : 'neutral'}>{items.length}</Badge> : null}
              </TabsTrigger>
              <TabsTrigger value="sprecher" testId="tab-sprecher">
                Sprecher & Rollen
              </TabsTrigger>
              <TabsTrigger value="zeitleiste" testId="tab-zeitleiste">
                Zeitleiste & Editor
              </TabsTrigger>
              <TabsTrigger value="besetzung" testId="tab-besetzung">
                Besetzung
              </TabsTrigger>
            </TabsList>
            <TabsContent value="pruefen" className="pt-5">
              {!speakers.length ? <EmptyState title="Nichts zu prüfen">Vorschläge erscheinen hier nach einer automatischen Erkennung.</EmptyState> : null}
              {speakers.length && review.isPending ? <Spinner label="Prüfliste wird erstellt …" /> : null}
              {review.error ? <ErrorBox error={review.error} onRetry={() => void review.refetch()} /> : null}
              {review.data ? (
                <ReviewQueue
                  projectId={projectId}
                  items={items}
                  reliable={review.data.reliable}
                  speakers={byId}
                  sources={sourceById}
                  onCompare={(x) => setPair({ a: x.speaker_ids[0], b: x.speaker_ids[1], item: x.id })}
                  onSplit={(sp) => setSplitting(sp.id)}
                  onTimeline={(source, at) => {
                    show('zeitleiste', source, at)
                  }}
                />
              ) : null}
            </TabsContent>
            <TabsContent value="sprecher" className="space-y-8 pt-5">
              {/* Rollen stehen vor der Sprecherliste, damit sie bei vielen Sprechern nicht ans Seitenende rutschen. */}
              <RolesSection projectId={projectId} roles={roles} speakers={speakers} suggestJob={suggestJob.latest} />
              <section aria-labelledby="speakers-title" className="space-y-3">
                <h2 id="speakers-title" className="font-display text-xl font-semibold">
                  Sprecher <span className="text-base text-muted">({speakers.length})</span>
                </h2>
                <div className="grid gap-4 xl:grid-cols-2">
                  {speakers.map((s) => (
                    <SpeakerCard
                      key={s.id}
                      projectId={projectId}
                      speaker={s}
                      speakers={speakers}
                      roles={roles}
                      sources={sourceById}
                      onCompare={(x, y) => setPair({ a: x, b: y })}
                    />
                  ))}
                </div>
              </section>
            </TabsContent>
            <TabsContent value="zeitleiste" className="pt-5">
              {editor.data ? (
                <SpeakerEditor
                  projectId={projectId}
                  sources={sources.data?.sources ?? []}
                  overview={overview.data}
                  info={editor.data}
                  sourceId={pickedSource}
                  focusAt={focusAt}
                  onSourceChange={(source, at) => show('zeitleiste', source, at ?? null)}
                  onCompare={(x, y) => setPair({ a: x, b: y })}
                />
              ) : editor.isPending ? (
                <Spinner label="Editor wird geladen …" />
              ) : null}
            </TabsContent>
            <TabsContent value="besetzung" className="pt-5">
              <CastOverview projectId={projectId} speakers={speakers} roles={roles} sources={sourceById} review={items} onReview={() => show('pruefen')} />
            </TabsContent>
          </Tabs>

          <RediarizeDialog
            projectId={projectId}
            analysis={overview.data.analysis}
            sources={overview.data.sources}
            open={rediarize}
            onOpenChange={setRediarize}
            first={!analyzed}
            onStart={(options) => diarize.mutateAsync({ force: analyzed, options })}
          />
          {pairA && pairB ? (
            <CompareDialog
              key={`${pairA.id}:${pairB.id}`}
              projectId={projectId}
              a={pairA}
              b={pairB}
              match={matchOf(pair?.item)}
              roles={roles}
              sources={sourceById}
              dialogueIds={new Set(overview.data.sources.filter((x) => x.dialogue_track).map((x) => x.id))}
              position={pair?.item ? `${pairs.findIndex((x) => x.id === pair.item) + 1} von ${pairs.length}` : undefined}
              onClose={() => setPair(null)}
              onDecided={nextPair}
              onSplit={(sp) => {
                setPair(null)
                setSplitting(sp.id)
              }}
            />
          ) : null}
          {split ? (
            <SpeakerSegmentsDialog
              key={split.id}
              projectId={projectId}
              speaker={split}
              speakers={speakers}
              roles={roles}
              sources={sourceById}
              suggest
              open
              onOpenChange={(o) => !o && setSplitting(null)}
            />
          ) : null}
        </>
      ) : null}
    </div>
  )
}
