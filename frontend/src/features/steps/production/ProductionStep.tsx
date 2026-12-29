import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  Clapperboard,
  Download,
  FileText,
  Gauge,
  HardDrive,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Square,
  Trash2,
  Wand2,
  Waves,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import { ApiError } from '../../../api/client'
import { media, productionApi, scriptApi, speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import { soundApi, soundKeys } from '../../../api/sound'
import type {
  ExportFile,
  ProductionChapter,
  ProductionDetail,
  ProductionPlan,
  ProductionSentence,
  ProductionSummary,
} from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import type { Track } from '../../../components/player/PlayerContext'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { ProgressBar } from '../../../components/ui/ProgressBar'
import { Select } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useJobsOfKind } from '../../../hooks/useJobs'
import { useSaveActions } from '../../../hooks/useSave'
import { cn } from '../../../lib/cn'
import { formatBytes, formatDateTime, formatDuration, formatNumber, percent, plural } from '../../../lib/format'
import { StepHeader } from '../../project/StepHeader'
import type { StepProps } from '../../project/stepProps'
import { SOUND_STEP, stepPath } from '../../project/steps'
import { ToolPortal } from '../../project/ToolSlot'
import { CuePanel } from '../resources/CuePanel'
import { describeEstimate, describeResources } from './productionLogic'

const EXPORT_LABEL: Record<string, string> = {
  m4b: 'Hörbuch (M4B mit Kapitelmarken)',
  mp3_full: 'MP3 – Gesamtdatei',
  mp3_chapter: 'MP3 – Kapitel',
  wav_master: 'WAV-Master (verlustfrei)',
  preview: 'Vorschau (MP3)',
  credits_txt: 'Credits (Text)',
  credits_json: 'Credits (JSON)',
  licenses_md: 'Lizenzen (Markdown)',
  licenses_html: 'Lizenzen (HTML)',
}

/** Begleitdokumente (Credits, Lizenzen): herunterladen, aber nicht abspielen */
const DOCUMENT_EXPORTS = new Set(['credits_txt', 'credits_json', 'licenses_md', 'licenses_html'])

const PROD_STATUS: Record<string, string> = {
  planned: 'Geplant',
  queued: 'Wartet',
  rendering: 'Vertonung läuft',
  exporting: 'Export läuft',
  done: 'Fertig',
  failed: 'Fehlgeschlagen',
  cancelled: 'Abgebrochen',
  paused: 'Pausiert',
}

const QC_TONE = { ok: 'success', warn: 'warning', failed: 'danger' } as const
const QC_LABEL = { ok: 'Geprüft', warn: 'Auffällig', failed: 'Fehlgeschlagen' } as const

const withSeparator = (text: string) => (text ? ` · ${text}` : '')

function exportTrack(e: ExportFile, title: string): Track {
  return {
    id: `export:${e.id}`,
    url: media.export(e.id),
    title: e.title || EXPORT_LABEL[e.kind] || 'Export',
    subtitle: title,
    duration: e.duration ?? undefined,
    download: e.download,
  }
}

function PlanPanel({
  projectId,
  plan,
  benchmarkJob,
}: {
  projectId: string
  plan: ProductionPlan
  benchmarkJob: ReturnType<typeof useJobsOfKind>
}) {
  const qc = useQueryClient()
  const bench = useMutation({
    mutationFn: () => productionApi.benchmark(projectId),
    onSuccess: (j) => upsertJob(qc, j),
  })
  const running = isActive(benchmarkJob.active)
  const e = plan.estimate
  const basis = Object.entries(e?.basis ?? {})
  return (
    <section className="space-y-4 rounded-2xl border border-line bg-surface-1 p-4" aria-labelledby="plan-title" data-testid="production-plan">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="plan-title" className="flex flex-1 items-center gap-2 font-display text-lg font-semibold">
          <Gauge className="size-5 text-accent-text" aria-hidden /> Planung
        </h2>
        <Button
          size="sm"
          variant={basis.length ? 'secondary' : 'primary'}
          icon={<Gauge className="size-3.5" aria-hidden />}
          loading={bench.isPending || running}
          onClick={() => bench.mutate()}
          data-testid="run-benchmark"
        >
          {basis.length ? 'Erneut messen' : 'Probesynthese messen'}
        </Button>
      </div>
      {plan.version ? (
        <p className="text-sm">
          <span className="text-muted">Freigegebene Version: </span>
          <span className="font-medium">
            Version {plan.version.number} – {plan.version.title}
          </span>
        </p>
      ) : null}
      <p className="text-sm" data-testid="estimate">
        {describeEstimate(plan)}
      </p>
      {e?.chapters?.length ? (
        <ul className="grid gap-1 text-xs text-muted sm:grid-cols-2">
          {e.chapters.map((c) => (
            <li key={c.idx}>
              Kapitel {c.idx + 1}: {c.title} · {c.sentences} Sätze
            </li>
          ))}
        </ul>
      ) : null}
      {basis.length ? (
        <div className="text-xs text-muted">
          <p className="font-medium text-fg">Gemessen auf diesem Server:</p>
          <ul>
            {basis.map(([engine, b]) => (
              <li key={engine}>
                {engine}: Echtzeitfaktor {formatNumber(b.rtf, 2)} ({b.cpu_threads} Threads, {formatDateTime(b.measured_at)})
              </li>
            ))}
          </ul>
          <p className="mt-1">Echtzeitfaktor 2 heißt: eine Minute Audio braucht etwa zwei Minuten Rechenzeit.</p>
        </div>
      ) : null}
      <p className="flex items-center gap-2 text-xs text-muted">
        <HardDrive className="size-3.5" aria-hidden /> Frei: {formatBytes(plan.disk.free)}
        {e ? ` · benötigt ca. ${formatBytes(e.bytes_needed)}` : ''}
      </p>
      {plan.voices.length ? (
        <div>
          <p className="hw-eyebrow mb-1">Stimmen in dieser Version</p>
          <ul className="space-y-1 text-sm">
            {plan.voices.map((v) => (
              <li key={v.voice_id} className="flex flex-wrap items-center gap-2">
                {v.allowed ? (
                  <CheckCircle2 className="size-4 text-success" aria-hidden />
                ) : (
                  <AlertTriangle className="size-4 text-danger" aria-hidden />
                )}
                <span className="font-medium">{v.name}</span>
                <span className="text-xs text-muted">
                  Version {v.version} · {v.engine}
                  {v.roles.length ? ` · ${v.roles.join(', ')}` : ''}
                </span>
                {!v.allowed ? <span className="text-xs text-danger">{v.reason}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {benchmarkJob.latest && (running || benchmarkJob.latest.status === 'failed') ? <InlineJob job={benchmarkJob.latest} /> : null}
      {bench.error ? <ErrorBox error={bench.error} compact onRetry={() => bench.mutate()} /> : null}
    </section>
  )
}

function ExportList({ prod, title }: { prod: ProductionSummary; title: string }) {
  const player = usePlayer()
  const sorted = [...prod.exports].sort(
    (a, b) => Object.keys(EXPORT_LABEL).indexOf(a.kind) - Object.keys(EXPORT_LABEL).indexOf(b.kind) || (a.chapter_idx ?? 0) - (b.chapter_idx ?? 0),
  )
  if (!sorted.length) return null
  return (
    <ul className="divide-y divide-line rounded-xl border border-line" data-testid="export-list">
      {sorted.map((e) => (
        <li key={e.id} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm" data-testid="export-row" data-kind={e.kind}>
          {DOCUMENT_EXPORTS.has(e.kind) ? (
            <span className="inline-flex size-8 items-center justify-center text-muted" aria-hidden>
              <FileText className="size-4" />
            </span>
          ) : (
            <IconButton size="sm" label={`${e.title || EXPORT_LABEL[e.kind]} abspielen`} onClick={() => player.load(exportTrack(e, title), { autoplay: true })}>
              <Play className="size-4" aria-hidden />
            </IconButton>
          )}
          <div className="min-w-0 flex-1">
            <p className="truncate font-medium">{e.kind === 'mp3_chapter' ? e.title : EXPORT_LABEL[e.kind] ?? e.title}</p>
            <p className="text-xs text-muted">
              {DOCUMENT_EXPORTS.has(e.kind) ? 'Nur tatsächlich verwendete Geräusche' : formatDuration(e.duration)} · {formatBytes(e.size)}
              {e.probe.codec ? ` · ${e.probe.codec}` : ''}
              {e.probe.sample_rate ? ` · ${(e.probe.sample_rate / 1000).toFixed(1)} kHz` : ''}
              {e.probe.chapters ? ` · ${e.probe.chapters} Kapitelmarken` : ''}
            </p>
          </div>
          <a
            href={e.download}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line-strong bg-surface-2 px-2.5 text-[0.8rem] font-medium hover:bg-surface-3"
            download
          >
            <Download className="size-3.5" aria-hidden /> Herunterladen
          </a>
        </li>
      ))}
    </ul>
  )
}

function SentenceRow({ s, roleColor, onChanged }: { s: ProductionSentence; roleColor: string | undefined; onChanged: () => void }) {
  const qc = useQueryClient()
  const player = usePlayer()
  const toast = useToast()
  const rerender = useMutation({
    mutationFn: () => productionApi.rerender(s.key),
    onSuccess: (j) => {
      upsertJob(qc, j)
      toast.info('Satz wird neu vertont', 'Die neue Variante erscheint hier, sobald sie fertig ist.')
    },
  })
  const choose = useMutation({
    mutationFn: (variant: number) => productionApi.choose(s.key, variant),
    onSuccess: () => onChanged(),
  })
  const selected = s.variants.find((v) => v.variant === s.selected_variant)
  const flags = selected?.qc.flags ?? []
  return (
    <li className="flex flex-wrap items-start gap-2 py-2 text-sm" data-testid="sentence-row">
      <span className="mt-1.5 size-2 shrink-0 rounded-full" style={{ backgroundColor: roleColor ?? 'var(--color-line-strong)' }} aria-hidden />
      <div className="min-w-0 flex-1">
        <p>{s.text}</p>
        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          {selected ? (
            <Badge tone={QC_TONE[selected.status]}>{QC_LABEL[selected.status]}</Badge>
          ) : (
            <Badge>Noch nicht vertont</Badge>
          )}
          {flags.map((f) => (
            <Badge key={f} tone="warning">
              {f}
            </Badge>
          ))}
          {s.variants.length > 1 ? (
            <label className="flex items-center gap-1 text-xs text-muted">
              Variante
              <Select
                className="w-auto py-0.5 text-xs"
                value={String(s.selected_variant ?? '')}
                onChange={(e) => choose.mutate(Number(e.target.value))}
                aria-label="Variante wählen"
              >
                {s.variants.map((v) => (
                  <option key={v.id} value={v.variant}>
                    {v.variant + 1} ({QC_LABEL[v.status]}, {formatDuration(v.duration)})
                  </option>
                ))}
              </Select>
            </label>
          ) : null}
        </div>
        {choose.error ? <ErrorBox error={choose.error} compact /> : null}
        {rerender.error ? <ErrorBox error={rerender.error} compact /> : null}
      </div>
      {selected ? (
        <IconButton
          size="sm"
          label="Satz anhören"
          onClick={() => player.load({ id: `render:${selected.id}`, url: selected.url, title: s.text.slice(0, 60), subtitle: `Variante ${selected.variant + 1}` }, { autoplay: true })}
        >
          <Play className="size-4" aria-hidden />
        </IconButton>
      ) : null}
      <IconButton size="sm" label="Satz neu vertonen" onClick={() => rerender.mutate()} disabled={rerender.isPending || !selected} data-testid="rerender-sentence">
        <RotateCcw className={cn('size-4', rerender.isPending && 'animate-spin')} aria-hidden />
      </IconButton>
    </li>
  )
}

function ChapterQc({ chapter, roleColors, onChanged }: { chapter: ProductionChapter; roleColors: Map<string, string>; onChanged: () => void }) {
  const [open, setOpen] = useState(false)
  const [onlyWarn, setOnlyWarn] = useState(chapter.warnings > 0)
  const sentences = chapter.blocks.flatMap((b) => b.sentences.map((s) => ({ s, role: b.role_id })))
  const shown = onlyWarn
    ? sentences.filter(({ s }) => {
        const sel = s.variants.find((v) => v.variant === s.selected_variant)
        return !sel || sel.status !== 'ok'
      })
    : sentences
  return (
    <section className="rounded-xl border border-line" aria-label={`Kapitel ${chapter.idx + 1}`} data-testid="production-chapter">
      <button
        type="button"
        className="flex w-full flex-wrap items-center gap-3 px-3 py-2 text-left"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="min-w-0 flex-1 font-medium">
          {chapter.idx + 1}. {chapter.title}
        </span>
        <span className="text-xs text-muted">
          {chapter.done} / {chapter.total} Sätze
        </span>
        {chapter.warnings ? <Badge tone="warning">{chapter.warnings} auffällig</Badge> : <Badge tone="success">ohne Befund</Badge>}
        <ProgressBar value={percent(chapter.done, chapter.total)} className="w-full" label={`Fortschritt Kapitel ${chapter.idx + 1}`} />
      </button>
      {open ? (
        <div className="border-t border-line px-3 pb-2">
          <label className="mt-2 flex items-center gap-2 text-xs text-muted">
            <input type="checkbox" checked={onlyWarn} onChange={(e) => setOnlyWarn(e.target.checked)} /> Nur auffällige Sätze zeigen
          </label>
          {!shown.length ? <p className="py-2 text-sm text-muted">Keine auffälligen Sätze.</p> : null}
          <ol className="divide-y divide-line">
            {shown.map(({ s, role }) => (
              <SentenceRow key={s.key} s={s} roleColor={role ? roleColors.get(role) : undefined} onChanged={onChanged} />
            ))}
          </ol>
        </div>
      ) : null}
    </section>
  )
}

function ProductionCard({
  projectId,
  summary,
  roleColors,
  projectTitle,
}: {
  projectId: string
  summary: ProductionSummary
  roleColors: Map<string, string>
  projectTitle: string
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const [del, setDel] = useState(false)
  const [showQc, setShowQc] = useState(false)
  const detail = useQuery({
    queryKey: qk.production(projectId, summary.id),
    queryFn: () => productionApi.get(summary.id),
    enabled: showQc,
  })
  const job = summary.job
  const running = isActive(job)
  const invalidate = () => void qc.invalidateQueries({ queryKey: ['p', projectId] })
  const control = useMutation({
    mutationFn: (action: 'pause' | 'resume' | 'cancel') => productionApi.control(summary.id, action),
    onSuccess: (j) => {
      upsertJob(qc, j)
      invalidate()
    },
  })
  const update = useMutation({
    mutationFn: () => productionApi.update(summary.id),
    onSuccess: (j) => {
      upsertJob(qc, j)
      invalidate()
      toast.info('Produktion wird aktualisiert', 'Nur geänderte Sätze und betroffene Kapitel werden neu erzeugt.')
    },
  })
  // Auftragsstatus hat Vorrang; ohne Auftrag (z. B. nach Neuladen) zählt der gespeicherte Produktionsstatus
  const status = job?.status ?? summary.status
  const paused = status === 'paused'
  const failed = status === 'failed' || status === 'cancelled'
  const title = summary.version ? `Version ${summary.version.number} – ${summary.version.title}` : 'Produktion'
  return (
    <article className="hw-card space-y-3 p-4" data-testid="production-card" data-status={summary.status}>
      <header className="flex flex-wrap items-center gap-2">
        <Clapperboard className="size-5 text-accent-text" aria-hidden />
        <h3 className="min-w-0 flex-1 font-display text-lg font-semibold">{title}</h3>
        <Badge tone={summary.status === 'done' ? 'success' : failed ? 'danger' : running ? 'info' : 'neutral'}>
          {paused ? 'Pausiert' : failed ? (status === 'cancelled' ? 'Abgebrochen' : 'Unterbrochen') : PROD_STATUS[summary.status] ?? summary.status}
        </Badge>
        {running && !paused ? (
          <Button size="sm" variant="secondary" icon={<Pause className="size-3.5" aria-hidden />} loading={control.isPending} onClick={() => control.mutate('pause')}>
            Pausieren
          </Button>
        ) : null}
        {paused || failed ? (
          <Button size="sm" icon={<Play className="size-3.5" aria-hidden />} loading={control.isPending} onClick={() => control.mutate('resume')} data-testid="resume-production">
            Fortsetzen
          </Button>
        ) : null}
        {running ? (
          <Button size="sm" variant="ghost" icon={<Square className="size-3.5" aria-hidden />} loading={control.isPending} onClick={() => control.mutate('cancel')}>
            Abbrechen
          </Button>
        ) : (
          <IconButton size="sm" label="Produktion löschen" onClick={() => setDel(true)}>
            <Trash2 className="size-4" aria-hidden />
          </IconButton>
        )}
      </header>
      <p className="text-xs text-muted">
        Gestartet {formatDateTime(summary.created_at)}
        {summary.finished_at ? ` · fertig ${formatDateTime(summary.finished_at)}` : ''}
        {summary.sound
          ? ` · mit Vertonungsplan ${summary.sound.plan_number ?? ''} (${summary.sound.events} Geräusche)`
          : summary.sound === null
            ? ' · ohne Soundstudio'
            : ''}
        {withSeparator(describeResources(summary.resources))}
      </p>
      {job && (running || failed) ? <InlineJob job={job} /> : null}
      {summary.stale_reasons.length ? (
        <Notice tone="warning" title="Nicht mehr aktuell">
          <ul className="list-disc pl-4">
            {summary.stale_reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </Notice>
      ) : null}
      <ExportList prod={summary} title={projectTitle} />
      {control.error ? <ErrorBox error={control.error} compact /> : null}
      {update.error ? <ErrorBox error={update.error} compact /> : null}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="secondary" onClick={() => setShowQc((s) => !s)} aria-expanded={showQc} data-testid="toggle-qc">
          {showQc ? 'Satzprüfung ausblenden' : 'Satzprüfung und Korrektur'}
        </Button>
        {!running && summary.status === 'done' ? (
          <Button size="sm" variant="ghost" icon={<RefreshCw className="size-3.5" aria-hidden />} loading={update.isPending} onClick={() => update.mutate()} data-testid="update-production">
            Korrekturen übernehmen
          </Button>
        ) : null}
      </div>
      {showQc ? (
        <div className="space-y-2" data-testid="qc-panel">
          <p className="text-xs text-muted">
            Jeder Satz wird auf Stille, Abschneiden, Übersteuerung und ungewöhnliche Länge geprüft. Neu vertonte Varianten bleiben erhalten; nach
            der Auswahl „Korrekturen übernehmen“ wählen – dann werden nur betroffene Kapitel neu gemischt.
          </p>
          {detail.isPending ? <Spinner label="Sätze werden geladen …" /> : null}
          {detail.error ? <ErrorBox error={detail.error} onRetry={() => void detail.refetch()} /> : null}
          {(detail.data as ProductionDetail | undefined)?.chapters.map((c) => (
            <ChapterQc key={c.idx} chapter={c} roleColors={roleColors} onChanged={() => void detail.refetch()} />
          ))}
        </div>
      ) : null}
      <ConfirmDialog
        open={del}
        onOpenChange={setDel}
        title="Produktion löschen?"
        confirmLabel="Löschen"
        danger
        onConfirm={async () => {
          await productionApi.remove(summary.id)
          invalidate()
        }}
      >
        <p>Exporte und Kapitelmischungen dieser Produktion werden gelöscht. Vertonte Sätze bleiben im Cache und werden wiederverwendet.</p>
      </ConfirmDialog>
    </article>
  )
}

export default function ProductionStep({ projectId, project, step }: StepProps) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const toast = useToast()
  const player = usePlayer()
  const save = useSaveActions()
  const [confirm, setConfirm] = useState(false)
  const [withoutSound, setWithoutSound] = useState(false)
  const planQ = useQuery({ queryKey: qk.plan(projectId, null), queryFn: () => productionApi.plan(projectId) })
  const prodsQ = useQuery({ queryKey: qk.productions(projectId), queryFn: () => productionApi.list(projectId) })
  const listQ = useQuery({ queryKey: qk.scriptList(projectId), queryFn: () => scriptApi.list(projectId) })
  const benchmarkJob = useJobsOfKind(projectId, 'benchmark')
  const previewJob = useJobsOfKind(projectId, 'preview')
  const plan = planQ.data
  const versionId = plan?.version?.status === 'approved' ? plan.version.id : null
  const speakersQ = useQuery({ queryKey: qk.speakers(projectId), queryFn: () => speakerApi.overview(projectId) })
  const roleColors = useMemo(() => new Map((speakersQ.data?.roles ?? []).map((r) => [r.id, r.color])), [speakersQ.data])
  const soundQ = useQuery({
    queryKey: soundKeys.overview(projectId),
    queryFn: () => soundApi.overview(projectId),
    enabled: project.sound_enabled,
  })
  const soundPlan = soundQ.data?.plan ?? null
  // Ein freigegebener, nicht veralteter Plan zur freizugebenden Skriptfassung wird eingemischt
  const soundReady =
    !!soundPlan && soundPlan.status === 'approved' && soundPlan.script_version_id === versionId && !soundPlan.stale
  const soundBlocked = project.sound_enabled && !soundReady && !withoutSound
  const productLabel = project.kind === 'radio_play' ? 'Hörspiel' : 'Hörbuch'

  const preview = useMutation({
    mutationFn: (vid: string) => productionApi.preview(projectId, vid),
    onSuccess: (j) => upsertJob(qc, j),
  })
  const start = useMutation({
    mutationFn: async (vid: string) => {
      // Gerade geänderte Platzierungen zuerst speichern – die Produktion friert den Serverstand ein
      if (!(await save.flushAll((key) => key.startsWith('cues:')))) {
        throw new ApiError(0, 'Eine Änderung an den Audioressourcen ist nicht gespeichert.', 'Bitte unter „Audioressourcen & Abspielreihenfolge“ wiederholen.')
      }
      return productionApi.start(projectId, vid, project.sound_enabled && !soundReady && withoutSound)
    },
    onSuccess: (r) => {
      upsertJob(qc, r.job)
      toast.success('Produktion gestartet', 'Sie läuft auf dem Server weiter – auch wenn du den Browser schließt.')
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
    },
  })

  const prods = prodsQ.data ?? []
  const full = prods.filter((p) => p.kind === 'full')
  const previews = prods.filter((p) => p.kind === 'preview')
  // Hörproben einzelner Übergänge gehören zur Abspielfolge, nicht hierher
  const latestPreview = previews.find((p) => !p.resources?.boundary)
  const activeFull = full.find((p) => isActive(p.job))
  const blocking = (plan?.problems ?? []).filter((p) => p.kind !== 'benchmark')
  const previewTarget = versionId ?? plan?.draft_id ?? null

  const primary = (
    <Button
      size="lg"
      icon={<Clapperboard className="size-4" aria-hidden />}
      disabled={!plan?.ready || !versionId || !!activeFull || soundBlocked || (project.sound_enabled && soundQ.isPending)}
      loading={start.isPending}
      onClick={() => setConfirm(true)}
      data-testid="start-production"
    >
      {productLabel} erzeugen
    </Button>
  )

  return (
    <div className="space-y-6">
      <StepHeader n={7} info={step} projectId={projectId} actions={primary}>
        Höre eine kurze Vorschau, miss die Geschwindigkeit deines Servers und erzeuge dann das Hörbuch. Exporte: M4B mit Kapitelmarken, MP3 je
        Kapitel und gesamt, WAV-Master – jeweils mit dem Hinweis auf synthetische Sprache in den Metadaten.
      </StepHeader>
      <ToolPortal>{plan ? <PlanPanel projectId={projectId} plan={plan} benchmarkJob={benchmarkJob} /> : null}</ToolPortal>

      {planQ.isPending || prodsQ.isPending ? <Spinner label="Produktion wird geladen …" /> : null}
      {planQ.error ? <ErrorBox error={planQ.error} onRetry={() => void planQ.refetch()} /> : null}
      {prodsQ.error ? <ErrorBox error={prodsQ.error} onRetry={() => void prodsQ.refetch()} /> : null}
      {start.error ? <ErrorBox error={start.error} onRetry={() => versionId && start.mutate(versionId)} /> : null}

      {blocking.length ? (
        <div className="space-y-2" data-testid="production-problems">
          {blocking.map((p) => (
            <Notice
              key={p.message}
              tone="warning"
              title={p.message}
              action={
                p.kind === 'approval' ? (
                  <Button size="sm" onClick={() => navigate(stepPath(projectId, 5))}>
                    Zum Skript
                  </Button>
                ) : p.kind === 'voice' ? (
                  <Button size="sm" onClick={() => navigate(stepPath(projectId, 4))}>
                    Zum Stimmenstudio
                  </Button>
                ) : p.kind === 'resource' ? (
                  <Button size="sm" onClick={() => document.getElementById('audioressourcen')?.scrollIntoView({ behavior: 'smooth' })}>
                    Zu den Audioressourcen
                  </Button>
                ) : undefined
              }
            >
              {p.hint}
            </Notice>
          ))}
        </div>
      ) : null}
      {project.sound_enabled && versionId ? (
        soundReady && soundPlan ? (
          <Notice tone="success" title={`Vertonungsplan ${soundPlan.number} ist freigegeben`} testId="sound-ready">
            {soundPlan.counts.assigned ?? 0} zugeordnete Geräusche, Atmosphären und Musikstücke werden eingemischt. Credits und Lizenzhinweise
            für die verwendeten Dateien liegen den Exporten bei.
          </Notice>
        ) : soundQ.data ? (
          <Notice
            tone={withoutSound ? 'info' : 'warning'}
            title={
              soundPlan?.status === 'approved' && soundPlan.stale
                ? 'Der Vertonungsplan ist veraltet'
                : 'Das Soundstudio ist noch nicht freigegeben'
            }
            testId="sound-not-ready"
            action={
              <Button size="sm" icon={<Waves className="size-3.5" aria-hidden />} onClick={() => navigate(stepPath(projectId, SOUND_STEP))}>
                Zum Soundstudio
              </Button>
            }
          >
            <p>
              Für diese Skriptfassung gibt es keinen freigegebenen Vertonungsplan. Prüfe und gib die Geräuschregie frei – oder produziere
              bewusst ohne Geräusche.
            </p>
            <label className="mt-2 flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={withoutSound}
                onChange={(e) => setWithoutSound(e.target.checked)}
                data-testid="without-sound"
              />
              Ohne Geräusche, Atmosphäre und Musik produzieren
            </label>
          </Notice>
        ) : null
      ) : null}
      {soundQ.error ? <ErrorBox error={soundQ.error} compact onRetry={() => void soundQ.refetch()} /> : null}
      {plan && !blocking.length && plan.estimate?.compute_seconds == null ? (
        <Notice tone="info" title="Laufzeit noch unbekannt">
          Starte rechts „Probesynthese messen“. Die Schätzung beruht dann auf der gemessenen Geschwindigkeit dieses Servers.
        </Notice>
      ) : null}

      {previewTarget ? (
        <div id="audioressourcen" className="scroll-mt-24">
          <CuePanel projectId={projectId} versionId={previewTarget} layer="production" />
        </div>
      ) : null}

      {/* Vorschau */}
      <section className="space-y-3 rounded-2xl border border-line bg-surface-1 p-4" aria-labelledby="preview-title" data-testid="preview-section">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="preview-title" className="flex flex-1 items-center gap-2 font-display text-lg font-semibold">
            <Wand2 className="size-5 text-accent-text" aria-hidden /> Vorschau
          </h2>
          <Button
            size="sm"
            variant={latestPreview ? 'secondary' : 'primary'}
            disabled={!previewTarget}
            loading={preview.isPending || isActive(previewJob.active)}
            onClick={() => previewTarget && preview.mutate(previewTarget)}
            data-testid="make-preview"
          >
            {latestPreview ? 'Neue Vorschau' : 'Vorschau erzeugen'}
          </Button>
        </div>
        <p className="text-sm text-muted">
          Etwa eine Minute aus dem Anfang mit mehreren Rollenwechseln – zum Prüfen von Stimmen, Pausen und Mischung. Funktioniert auch mit dem
          Entwurf.
          {plan?.resources?.count && !plan.resources.skipped
            ? ' Zusätzliche Audioressourcen sind nur enthalten, wenn ihre Stelle in diesem Ausschnitt liegt; andere Stellen hörst du oben über „Übergang anhören“.'
            : ''}
        </p>
        {previewJob.latest && (isActive(previewJob.latest) || previewJob.latest.status === 'failed') ? <InlineJob job={previewJob.latest} /> : null}
        {preview.error ? <ErrorBox error={preview.error} compact /> : null}
        {latestPreview?.exports.length ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              icon={<Play className="size-3.5" aria-hidden />}
              onClick={() => player.load(exportTrack(latestPreview.exports[0], project.title), { autoplay: true })}
              data-testid="play-preview"
            >
              Vorschau abspielen
            </Button>
            <span className="text-xs text-muted">
              {latestPreview.version ? `Version ${latestPreview.version.number}` : ''} · {formatDateTime(latestPreview.created_at)}
              {withSeparator(describeResources(latestPreview.resources))}
            </span>
          </div>
        ) : null}
      </section>

      {/* Produktionen */}
      <section className="space-y-3" aria-labelledby="prods-title">
        <h2 id="prods-title" className="font-display text-xl font-semibold">
          Produktionen
        </h2>
        {!full.length && prodsQ.data ? (
          <EmptyState icon={<Clapperboard className="size-8" aria-hidden />} title="Noch kein Hörbuch erzeugt">
            {listQ.data?.approved_ids.length
              ? 'Prüfe die Planung und wähle „Hörbuch erzeugen“.'
              : 'Gib zuerst in Schritt 5 eine Skriptversion frei.'}
          </EmptyState>
        ) : null}
        {full.map((p) => (
          <ProductionCard key={p.id} projectId={projectId} summary={p} roleColors={roleColors} projectTitle={project.title} />
        ))}
      </section>

      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={`${productLabel} jetzt erzeugen?`}
        confirmLabel={`${productLabel} erzeugen`}
        onConfirm={async () => {
          if (versionId) await start.mutateAsync(versionId)
        }}
        testId="confirm-production"
      >
        {plan ? (
          <div className="space-y-2 text-sm">
            <p>
              Version {plan.version?.number} – {plan.version?.title}
            </p>
            <p>{describeEstimate(plan)}</p>
            {project.sound_enabled ? (
              <p data-testid="confirm-sound">
                {soundReady && soundPlan
                  ? `Geräuschregie: Vertonungsplan ${soundPlan.number} wird eingemischt.`
                  : 'Geräuschregie: Es wird ausdrücklich ohne Geräusche, Atmosphäre und Musik produziert.'}
              </p>
            ) : null}
            {plan.resources && (plan.resources.count || plan.resources.skipped) ? (
              <p data-testid="confirm-resources">
                Audioressourcen:{' '}
                {plan.resources.skipped
                  ? 'Es wird ausdrücklich ohne zusätzliche Audioressourcen produziert.'
                  : `${plural(plan.resources.count, 'Einspielung', 'Einspielungen')}, zusätzlich ${formatDuration(plan.resources.added_seconds)}.`}
              </p>
            ) : null}
            <p>
              Speicherbedarf ca. {formatBytes(plan.estimate?.bytes_needed)} (frei: {formatBytes(plan.disk.free)}).
            </p>
            <p className="text-muted">
              Es läuft immer nur ein rechenintensiver Auftrag. Du kannst die Produktion pausieren, fortsetzen oder abbrechen; bereits vertonte Sätze
              bleiben erhalten.
            </p>
          </div>
        ) : null}
      </ConfirmDialog>
    </div>
  )
}
