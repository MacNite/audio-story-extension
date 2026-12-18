import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Combine, Info, Mic, Play, RefreshCw, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import { sourceApi, speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Speaker, SpeakerMatch } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Field, Input } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useJobsOfKind } from '../../../hooks/useJobs'
import { formatPercent } from '../../../lib/format'
import { StepHeader } from '../../project/StepHeader'
import type { StepProps } from '../../project/stepProps'
import { stepPath } from '../../project/steps'
import { ToolPortal } from '../../project/ToolSlot'
import { clipTrack } from '../common'
import { RolesSection } from './RolesSection'
import { SpeakerCard } from './SpeakerCard'
import { limitSummary, parseSpeakerLimit } from './speakerLimit'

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

function MatchRow({
  match,
  a,
  b,
  projectId,
}: {
  match: SpeakerMatch
  a: Speaker
  b: Speaker
  projectId: string
}) {
  const qc = useQueryClient()
  const player = usePlayer()
  const [ask, setAsk] = useState(false)
  const reject = useMutation({
    mutationFn: () => speakerApi.decideMatch(match.id, 'reject'),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.speakers(projectId) }),
  })
  const sample = (s: Speaker) => {
    const c = s.clips[0]
    return c ? (
      <Button size="sm" variant="ghost" icon={<Play className="size-3.5" aria-hidden />} onClick={() => player.load(clipTrack(c, s), { autoplay: true })}>
        Probe
      </Button>
    ) : null
  }
  return (
    <li className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-surface-1 px-4 py-3" data-testid="speaker-match">
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="inline-flex items-center gap-1.5 font-medium">
          <span className="size-2.5 rounded-full" style={{ backgroundColor: a.color }} aria-hidden />
          {a.name} <span className="text-xs text-subtle">({a.source_name})</span>
        </span>
        {sample(a)}
        <span className="text-muted">klingt wie</span>
        <span className="inline-flex items-center gap-1.5 font-medium">
          <span className="size-2.5 rounded-full" style={{ backgroundColor: b.color }} aria-hidden />
          {b.name} <span className="text-xs text-subtle">({b.source_name})</span>
        </span>
        {sample(b)}
        <Badge tone="info">Ähnlichkeit {formatPercent(match.similarity * 100)}</Badge>
      </div>
      <div className="flex gap-2">
        <Button size="sm" variant="ghost" icon={<X className="size-3.5" aria-hidden />} loading={reject.isPending} onClick={() => reject.mutate()}>
          Verschiedene Personen
        </Button>
        <Button size="sm" variant="secondary" icon={<Combine className="size-3.5" aria-hidden />} onClick={() => setAsk(true)}>
          Gleiche Person …
        </Button>
      </div>
      {reject.error ? <ErrorBox error={reject.error} compact className="w-full" /> : null}
      <ConfirmDialog
        open={ask}
        onOpenChange={setAsk}
        title="Sprecher zusammenführen?"
        confirmLabel="Zusammenführen"
        testId="match-confirm"
        onConfirm={async () => {
          await speakerApi.decideMatch(match.id, 'accept')
          await qc.invalidateQueries({ queryKey: ['p', projectId] })
        }}
      >
        <p>
          „{b.name}“ aus „{b.source_name}“ wird mit „{a.name}“ aus „{a.source_name}“ zusammengeführt. Abschnitte und Hörproben beider Bücher
          gehören dann zu einem Sprecher – so entsteht eine gemeinsame Stimme über beide Bücher.
        </p>
        <p>Nur bestätigen, wenn du sicher bist, dass es dieselbe Person ist.</p>
      </ConfirmDialog>
    </li>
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
  // Höchstzahl erkannter Sprecher je Quelle: Projektwert vom Server, bis hier geändert wird
  const limits = overview.data?.limits
  const upper = limits?.upper ?? 50
  const [limitRaw, setLimitRaw] = useState<string | null>(null)
  const limitText = limitRaw ?? String(limits?.max_speakers ?? 10)
  const limit = parseSpeakerLimit(limitText, upper)
  const limited = diarizeJob.latest?.status === 'succeeded' && !diarizeJob.active ? limitSummary(diarizeJob.latest.result) : null
  const limitField = (
    <Field
      label="Höchstens Sprecher je Quelle"
      help={`Weitere, kleinere Stimmgruppen werden der ähnlichsten Stimme zugeordnet (Standard ${limits?.default ?? 10}, höchstens ${upper}).`}
      error={limit === null ? `Bitte eine ganze Zahl von 1 bis ${upper} eingeben.` : null}
      className="w-full max-w-sm text-left"
    >
      {({ id, describedBy }) => (
        <Input
          id={id}
          aria-describedby={describedBy}
          aria-invalid={limit === null || undefined}
          type="number"
          inputMode="numeric"
          min={1}
          max={upper}
          step={1}
          value={limitText}
          onChange={(e) => setLimitRaw(e.target.value)}
          className="w-28"
          data-testid="max-speakers"
        />
      )}
    </Field>
  )

  const diarize = useMutation({
    mutationFn: (force: boolean) => speakerApi.diarize(projectId, force, limit ?? undefined),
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
        Prüfe die erkannten Sprecher und ihre Hörproben, führe gleiche Stimmen über Bücher hinweg zusammen und ordne die Sprecher den Rollen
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
      {diarize.error ? <ErrorBox error={diarize.error} onRetry={() => diarize.mutate(false)} /> : null}
      {limited ? (
        <Notice tone="info" title={`Auf ${limited.limit} Sprecher je Quelle begrenzt`} testId="speaker-limit-notice">
          {limited.merged} kleinere Stimmgruppen wurden der jeweils ähnlichsten Stimme zugeordnet. Falsch zugeordnete Abschnitte kannst du in
          einer Sprecherkarte als neuen Sprecher abtrennen – oder „Neu erkennen“ mit einer höheren Höchstzahl starten.
        </Notice>
      ) : null}

      {overview.isPending ? <Spinner label="Sprecher werden geladen …" /> : null}
      {overview.error ? <ErrorBox error={overview.error} onRetry={() => void overview.refetch()} /> : null}

      {overview.data && !speakers.length && !diarizing ? (
        <EmptyState
          icon={<Mic className="size-8" aria-hidden />}
          title="Noch keine Sprecher erkannt"
          action={
            <div className="flex flex-col items-center gap-3">
              {limitField}
              <Button variant="primary" loading={diarize.isPending} disabled={limit === null} onClick={() => diarize.mutate(false)}>
                Sprecher erkennen
              </Button>
            </div>
          }
        >
          Die Sprechererkennung braucht ein Transkript (Schritt 2).
        </EmptyState>
      ) : null}

      {/* Rollen stehen vor der Sprecherliste, damit sie bei vielen erkannten Sprechern nicht ans Seitenende rutschen. */}
      {overview.data ? <RolesSection projectId={projectId} roles={roles} speakers={speakers} suggestJob={suggestJob.latest} /> : null}

      {overview.data?.matches.length ? (
        <section aria-labelledby="matches-title" className="space-y-3">
          <h2 id="matches-title" className="font-display text-xl font-semibold">
            Gleiche Stimme in mehreren Büchern?
          </h2>
          <p className="text-sm text-muted">Diese Sprecher klingen sehr ähnlich. Zusammengeführt wird erst nach deiner Bestätigung.</p>
          <ul className="space-y-2">
            {overview.data.matches.map((m) => {
              const a = byId.get(m.a)
              const b = byId.get(m.b)
              return a && b ? <MatchRow key={m.id} match={m} a={a} b={b} projectId={projectId} /> : null
            })}
          </ul>
        </section>
      ) : null}

      {speakers.length ? (
        <section aria-labelledby="speakers-title" className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="speakers-title" className="flex-1 font-display text-xl font-semibold">
              Sprecher <span className="text-base text-muted">({speakers.length})</span>
            </h2>
            {limits ? (
              <span className="text-xs text-muted" data-testid="speaker-limit">
                höchstens {limits.max_speakers} je Quelle
              </span>
            ) : null}
            <Button size="sm" variant="ghost" icon={<RefreshCw className="size-3.5" aria-hidden />} disabled={diarizing} onClick={() => setRediarize(true)}>
              Neu erkennen
            </Button>
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            {speakers.map((s) => (
              <SpeakerCard key={s.id} projectId={projectId} speaker={s} speakers={speakers} roles={roles} source={sourceById.get(s.source_id)} />
            ))}
          </div>
        </section>
      ) : null}

      <ConfirmDialog
        open={rediarize}
        onOpenChange={setRediarize}
        title="Sprecher neu erkennen?"
        confirmLabel="Neu erkennen"
        danger
        confirmDisabled={limit === null}
        onConfirm={() => diarize.mutateAsync(true)}
      >
        <p>
          Die Sprechererkennung läuft erneut über alle Quellen. Umbenennungen, Zusammenführungen, Hörproben und manuelle Zuordnungen können dabei
          verloren gehen. Rollen bleiben bestehen, ihre Sprecherzuordnung musst du ggf. erneuern.
        </p>
        <div className="mt-3">{limitField}</div>
      </ConfirmDialog>
    </div>
  )
}
