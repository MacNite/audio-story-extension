import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Info, Mic, RefreshCw, Undo2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import { sourceApi, speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { DiarizeOptions } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Spinner } from '../../../components/ui/Spinner'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../../../components/ui/Tabs'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useJobsOfKind } from '../../../hooks/useJobs'
import { plural } from '../../../lib/format'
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
import { SpeakerTimeline } from './SpeakerTimeline'
import { urgentCount } from './speakerLogic'
import { useAnalysisForm } from './useAnalysisForm'
import { useSpeakerActions } from './useSpeakerActions'

type View = 'pruefen' | 'sprecher' | 'zeitleiste' | 'besetzung'

function Glossary() {
  return (
    <section className="space-y-3 rounded-xl border border-line bg-surface-1 p-4 text-sm" aria-labelledby="glossar-title">
      <h3 id="glossar-title" className="flex items-center gap-2 font-semibold">
        <Info className="size-4 text-info" aria-hidden /> Begriffe
      </h3>
      <dl className="space-y-2">
        <div>
          <dt className="font-semibold">Sprecher</dt>
          <dd className="text-muted">Eine akustisch erkannte Stimme in der Aufnahme – automatisch gefunden, mit Hörproben.</dd>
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

  // Ansicht: solange der Nutzer nicht wählt, zuerst Wichtiges prüfen – sonst die Sprecherliste
  const [picked, setPicked] = useState<View | null>(null)
  const [initial, setInitial] = useState<View | null>(null)
  if (!initial && review.data) setInitial(urgent ? 'pruefen' : 'sprecher')
  const view: View = picked ?? initial ?? 'sprecher'
  const [pair, setPair] = useState<{ a: string; b: string; item?: string } | null>(null)
  const [splitting, setSplitting] = useState<string | null>(null)
  const [timeline, setTimeline] = useState<{ source: string | null; at: number | null }>({ source: null, at: null })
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
    mutationFn: () => speakerApi.confirm(projectId),
    onSuccess: () => {
      toast.success('Sprecher bestätigt', 'Weiter im Stimmenstudio.')
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      navigate(stepPath(projectId, 4))
    },
  })

  const unconfirmed = roles.filter((r) => !r.confirmed)
  const blockReason = !speakers.length
    ? 'Es wurden noch keine Sprecher erkannt.'
    : !roles.length
      ? 'Lege mindestens eine Rolle an (z. B. „Erzähler“).'
      : unconfirmed.length
        ? `Offene Rollenvorschläge: ${unconfirmed.map((r) => r.name).join(', ')}`
        : null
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
        disabled={!!blockReason || diarizing}
        loading={confirm.isPending}
        onClick={() => confirm.mutate()}
        iconRight={confirmed ? undefined : <ArrowRight className="size-4" aria-hidden />}
      >
        {confirmed ? 'Erneut bestätigen' : 'Sprecher bestätigen'}
      </Button>
    </div>
  )

  return (
    <div className="space-y-8">
      <StepHeader n={3} info={step} projectId={projectId} actions={primary}>
        Entscheide zuerst die wenigen auffälligen Stellen, führe gleiche Stimmen über Folgen hinweg zusammen und ordne die Sprecher den Rollen
        der Geschichte zu.
      </StepHeader>
      <ToolPortal>
        <Glossary />
      </ToolPortal>
      {blockReason && speakers.length ? (
        <p className="text-sm text-muted" data-testid="block-reason">
          {blockReason}
        </p>
      ) : null}
      {confirm.error ? <ErrorBox error={confirm.error} onRetry={() => confirm.mutate()} /> : null}
      {diarizeJob.active ? <InlineJob job={diarizeJob.active} /> : null}
      {diarizeJob.latest?.status === 'failed' && !diarizeJob.active ? <InlineJob job={diarizeJob.latest} /> : null}
      {diarize.error ? <ErrorBox error={diarize.error} /> : null}
      <InlineJob job={profileJob.active} />

      {overview.isPending ? <Spinner label="Sprecher werden geladen …" /> : null}
      {overview.error ? <ErrorBox error={overview.error} onRetry={() => void overview.refetch()} /> : null}

      {overview.data && !speakers.length && !diarizing ? (
        <EmptyState
          icon={<Mic className="size-8" aria-hidden />}
          title="Noch keine Sprecher erkannt"
          action={
            <div className="mx-auto flex max-w-2xl flex-col items-center gap-4">
              <AnalysisFields form={form} analysis={overview.data.analysis} />
              <Button
                variant="primary"
                loading={diarize.isPending}
                disabled={!form.options}
                onClick={() => form.options && diarize.mutate({ force: false, options: form.options })}
              >
                Sprecher erkennen
              </Button>
            </div>
          }
        >
          Die Sprechererkennung braucht ein Transkript (Schritt 2).
        </EmptyState>
      ) : null}

      {overview.data && !speakers.length ? (
        <RolesSection projectId={projectId} roles={roles} speakers={speakers} suggestJob={suggestJob.latest} />
      ) : null}

      {overview.data && speakers.length ? (
        <>
          <section aria-label="Überblick" className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="min-w-0 flex-1 basis-60 text-sm" data-testid="speaker-summary">
                <strong>{plural(speakers.length, 'Sprecher', 'Sprecher')}</strong> in {plural(overview.data.sources.filter((x) => x.analyzed).length, 'Folge', 'Folgen')},{' '}
                {speakers.filter((s) => s.verified).length} geprüft
                {items.length ? `, ${plural(items.length, 'offene Prüfung', 'offene Prüfungen')}` : ''}
              </p>
              {overview.data.undo ? (
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Undo2 className="size-3.5" aria-hidden />}
                  loading={undo.isPending}
                  disabled={diarizing}
                  onClick={() => undo.mutate()}
                  title={overview.data.undo.label}
                  data-testid="speaker-undo"
                >
                  Rückgängig: <span className="max-w-48 truncate">{overview.data.undo.label}</span>
                </Button>
              ) : null}
              <Button size="sm" variant="ghost" icon={<RefreshCw className="size-3.5" aria-hidden />} disabled={diarizing} onClick={() => setRediarize(true)}>
                Neu erkennen
              </Button>
            </div>
            <SourceList projectId={projectId} sources={overview.data.sources} sourceById={sourceById} analysis={overview.data.analysis} />
          </section>

          <Tabs value={view} onValueChange={(v) => setPicked(v as View)}>
            <TabsList label="Ansichten">
              <TabsTrigger value="pruefen" testId="tab-pruefen">
                Prüfen {items.length ? <Badge tone={urgent ? 'warning' : 'neutral'}>{items.length}</Badge> : null}
              </TabsTrigger>
              <TabsTrigger value="sprecher" testId="tab-sprecher">
                Sprecher & Rollen
              </TabsTrigger>
              <TabsTrigger value="zeitleiste" testId="tab-zeitleiste">
                Zeitleiste
              </TabsTrigger>
              <TabsTrigger value="besetzung" testId="tab-besetzung">
                Besetzung
              </TabsTrigger>
            </TabsList>
            <TabsContent value="pruefen" className="pt-5">
              {review.isPending ? <Spinner label="Prüfliste wird erstellt …" /> : null}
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
                    setTimeline({ source, at })
                    setPicked('zeitleiste')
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
              <SpeakerTimeline
                projectId={projectId}
                sources={(sources.data?.sources ?? []).filter((x) => overview.data.sources.some((o) => o.id === x.id && o.analyzed))}
                speakers={speakers}
                sourceId={timeline.source}
                focusAt={timeline.at}
                onSourceChange={(source) => setTimeline({ source, at: null })}
                onCompare={(x, y) => setPair({ a: x, b: y })}
              />
            </TabsContent>
            <TabsContent value="besetzung" className="pt-5">
              <CastOverview projectId={projectId} speakers={speakers} roles={roles} sources={sourceById} review={items} onReview={() => setPicked('pruefen')} />
            </TabsContent>
          </Tabs>

          <RediarizeDialog
            projectId={projectId}
            analysis={overview.data.analysis}
            sources={overview.data.sources}
            open={rediarize}
            onOpenChange={setRediarize}
            onStart={(options) => diarize.mutateAsync({ force: true, options })}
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
