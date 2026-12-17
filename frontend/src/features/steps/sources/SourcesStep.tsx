import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core'
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowDown,
  ArrowRight,
  ArrowUp,
  CheckCircle2,
  FileAudio,
  GripVertical,
  HardDrive,
  ListMusic,
  MoreHorizontal,
  Pause,
  Pencil,
  Play,
  RefreshCw,
  RotateCcw,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { useMemo, useRef, useState, type DragEvent } from 'react'
import { useNavigate } from 'react-router'
import { isApiError } from '../../../api/client'
import { sourceApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Job, Source, SourceList, UploadInfo } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { usePlayer, usePlayerTime } from '../../../components/player/PlayerContext'
import { StaticWaveform } from '../../../components/player/Waveform'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Input, Segmented } from '../../../components/ui/Field'
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from '../../../components/ui/Menu'
import { ProgressBar } from '../../../components/ui/ProgressBar'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { useJobsOfKind } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { useUploads } from '../../../hooks/useUploads'
import { cn } from '../../../lib/cn'
import {
  formatBytes,
  formatClock,
  formatDateTime,
  formatDuration,
  formatNumber,
  formatPercent,
  formatRate,
  shortHash,
} from '../../../lib/format'
import { AUDIO_EXTENSIONS, isAllowedAudio, uploadPercent, type UploadItem } from '../../../lib/upload'
import { StepHeader } from '../../project/StepHeader'
import type { StepProps } from '../../project/stepProps'
import { stepPath } from '../../project/steps'
import { sourceTrack, usageOf, usageToFlags } from '../common'

const LOW_SPACE = 5 * 1000 * 1000 * 1000

// ---------------------------------------------------------------------------- Uploads
function UploadRow({ item, onPause, onResume, onCancel, onDismiss }: {
  item: UploadItem
  onPause: () => void
  onResume: () => void
  onCancel: () => void
  onDismiss: () => void
}) {
  const pct = uploadPercent(item)
  const stateLabel: Record<UploadItem['state'], string> = {
    pending: 'Wartet …',
    creating: 'Wird vorbereitet …',
    uploading: 'Lädt hoch',
    paused: 'Pausiert',
    completing: 'Wird geprüft (Format, Prüfsumme, Kapitel) …',
    done: 'Hochgeladen – Analyse gestartet',
    error: 'Fehler',
    cancelled: 'Abgebrochen',
  }
  return (
    <li className="rounded-xl border border-line bg-surface-2 p-3" data-testid="upload-row" data-state={item.state}>
      <div className="flex items-center gap-3">
        <FileAudio className="size-5 shrink-0 text-subtle" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold">{item.name}</p>
          <p className="text-xs text-muted">
            {stateLabel[item.state]}
            {item.resumed && item.state !== 'done' ? ' · fortgesetzt' : ''} · {formatBytes(item.sent)} von {formatBytes(item.size)}
            {item.state === 'uploading' ? ` · ${formatRate(item.speed)}` : ''}
          </p>
        </div>
        <span className="text-sm font-semibold tabular-nums">{formatPercent(pct)}</span>
        <div className="flex gap-1">
          {item.state === 'uploading' || item.state === 'pending' || item.state === 'creating' ? (
            <IconButton label={`${item.name} pausieren`} size="sm" onClick={onPause}>
              <Pause className="size-4" aria-hidden />
            </IconButton>
          ) : null}
          {item.state === 'paused' || item.state === 'error' ? (
            <IconButton label={item.state === 'error' ? `${item.name} erneut versuchen` : `${item.name} fortsetzen`} size="sm" onClick={onResume}>
              {item.state === 'error' ? <RotateCcw className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
            </IconButton>
          ) : null}
          {item.state !== 'done' && item.state !== 'cancelled' && item.state !== 'completing' ? (
            <IconButton label={`${item.name} abbrechen`} size="sm" onClick={onCancel}>
              <X className="size-4" aria-hidden />
            </IconButton>
          ) : (
            <IconButton label="Aus der Liste entfernen" size="sm" onClick={onDismiss} disabled={item.state === 'completing'}>
              <X className="size-4" aria-hidden />
            </IconButton>
          )}
        </div>
      </div>
      <ProgressBar
        className="mt-2"
        value={pct}
        label={`Upload ${item.name}`}
        indeterminate={item.state === 'completing'}
        tone={item.state === 'error' ? 'danger' : item.state === 'paused' ? 'warning' : item.state === 'done' ? 'success' : 'accent'}
      />
      {item.error ? <ErrorBox className="mt-2" compact message={item.error.message} hint={item.error.hint} onRetry={onResume} /> : null}
    </li>
  )
}

function DropZone({ onFiles, disabled }: { onFiles: (files: File[]) => void; disabled?: boolean }) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const handleDrop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    onFiles(Array.from(e.dataTransfer.files))
  }
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault()
        setOver(true)
      }}
      onDragLeave={() => setOver(false)}
      onDrop={handleDrop}
      className={cn(
        'flex flex-col items-center justify-center gap-3 rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-colors',
        over ? 'border-accent bg-accent-soft/60' : 'border-line-strong bg-surface-1',
      )}
      data-testid="dropzone"
    >
      <Upload className="size-8 text-subtle" aria-hidden />
      <div>
        <p className="font-display text-lg font-semibold">Hörbücher hierher ziehen</p>
        <p className="mt-1 text-sm text-muted">
          {AUDIO_EXTENSIONS.map((e) => e.toUpperCase()).join(', ')} · ohne Kopierschutz · große Dateien werden in Teilen übertragen und
          lassen sich nach Abbruch fortsetzen.
        </p>
      </div>
      <Button variant="secondary" icon={<FileAudio className="size-4" aria-hidden />} onClick={() => inputRef.current?.click()} disabled={disabled}>
        Dateien auswählen …
      </Button>
      <input
        ref={inputRef}
        type="file"
        multiple
        accept={`${AUDIO_EXTENSIONS.map((e) => `.${e}`).join(',')},audio/*`}
        className="sr-only"
        aria-label="Hörbuchdateien auswählen"
        data-testid="file-input"
        onChange={(e) => {
          onFiles(Array.from(e.target.files ?? []))
          e.target.value = ''
        }}
      />
    </div>
  )
}

// ---------------------------------------------------------------------------- Quelle
function SourceName({ source }: { source: Source }) {
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState(source.display_name)
  const save = useSave()
  const qc = useQueryClient()
  const commit = async () => {
    setEditing(false)
    const v = value.trim()
    if (!v || v === source.display_name) {
      setValue(source.display_name)
      return
    }
    await save.run(`source-name:${source.id}`, async () => {
      const s = await sourceApi.patch(source.id, { display_name: v })
      qc.setQueryData<SourceList>(qk.sources(source.project_id), (prev) =>
        prev ? { ...prev, sources: prev.sources.map((x) => (x.id === s.id ? s : x)) } : prev,
      )
    })
  }
  if (editing) {
    return (
      <Input
        autoFocus
        aria-label="Anzeigename der Quelle"
        value={value}
        maxLength={300}
        onChange={(e) => setValue(e.target.value)}
        onBlur={() => void commit()}
        onKeyDown={(e) => {
          if (e.key === 'Enter') void commit()
          if (e.key === 'Escape') {
            setValue(source.display_name)
            setEditing(false)
          }
        }}
        className="max-w-md py-1 text-base font-semibold"
      />
    )
  }
  return (
    <div className="flex min-w-0 items-center gap-1.5">
      <h3 className="truncate font-display text-lg font-semibold">{source.display_name}</h3>
      <IconButton label={`„${source.display_name}“ umbenennen`} size="sm" onClick={() => setEditing(true)}>
        <Pencil className="size-3.5" aria-hidden />
      </IconButton>
    </div>
  )
}

function SourceWave({ source }: { source: Source }) {
  const player = usePlayer()
  const t = usePlayerTime()
  const peaks = useQuery({
    queryKey: qk.peaks(source.id),
    queryFn: () => sourceApi.peaks(source.id),
    enabled: source.has_peaks,
    staleTime: 60 * 60 * 1000,
  })
  if (!source.has_peaks) return null
  if (!peaks.data) return <div className="h-14 animate-pulse-soft rounded-lg bg-surface-2" aria-hidden />
  const current = player.isCurrent(`source:${source.id}`)
  return (
    <StaticWaveform
      peaks={peaks.data.peaks}
      duration={peaks.data.duration}
      position={current ? t : null}
      label={`Wellenform von ${source.display_name} – klicken zum Abspielen ab Position`}
      onSeek={(time) => player.playAt(sourceTrack(source), time)}
    />
  )
}

function SourceCard({
  source,
  index,
  count,
  rightsStatement,
  duplicateOf,
  analyzeJob,
  onMove,
  onDelete,
  onRetranscribe,
}: {
  source: Source
  index: number
  count: number
  rightsStatement: string
  duplicateOf: Source | undefined
  analyzeJob: Job | null
  onMove: (dir: -1 | 1) => void
  onDelete: () => void
  onRetranscribe: () => void
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: source.id })
  const save = useSave()
  const qc = useQueryClient()
  const player = usePlayer()
  const setSource = (s: Source) =>
    qc.setQueryData<SourceList>(qk.sources(source.project_id), (prev) =>
      prev ? { ...prev, sources: prev.sources.map((x) => (x.id === s.id ? s : x)) } : prev,
    )
  const [usageErr, setUsageErr] = useState<unknown>(null)
  const setUsage = async (v: 'text' | 'voice' | 'both') => {
    setUsageErr(null)
    await save.run(`usage:${source.id}`, async () => {
      try {
        setSource(await sourceApi.patch(source.id, usageToFlags(v)))
      } catch (err) {
        setUsageErr(err)
        throw err
      }
    })
  }
  const setRights = async (confirmed: boolean) => {
    await save.run(`rights:${source.id}`, async () => {
      setSource(await sourceApi.rights(source.id, confirmed, rightsStatement))
      void qc.invalidateQueries({ queryKey: qk.steps(source.project_id) })
    })
  }
  const reanalyze = useMutation({
    mutationFn: () => sourceApi.reanalyze(source.id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['p', source.project_id] }),
  })
  const ready = source.status === 'ready'
  const statusBadge =
    source.status === 'ready' ? (
      <Badge tone="success" icon={<CheckCircle2 className="size-3" aria-hidden />}>
        Analysiert
      </Badge>
    ) : source.status === 'error' ? (
      <Badge tone="danger">Analyse fehlgeschlagen</Badge>
    ) : (
      <Badge tone="accent">Wird analysiert …</Badge>
    )
  const transcriptBadge =
    source.transcript_status === 'approved' ? (
      <Badge tone="success">Transkript freigegeben</Badge>
    ) : source.transcript_status === 'ready' ? (
      <Badge tone="info">Transkript bereit</Badge>
    ) : source.transcript_status === 'queued' || source.transcript_status === 'running' ? (
      <Badge tone="accent">Transkription läuft</Badge>
    ) : source.transcript_status === 'error' ? (
      <Badge tone="danger">Transkription fehlgeschlagen</Badge>
    ) : null
  return (
    <li
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={cn('hw-card p-4 md:p-5', isDragging && 'relative z-10 opacity-90 ring-2 ring-accent')}
      data-testid="source-card"
      aria-label={`Quelle ${source.display_name}`}
    >
      <div className="flex items-start gap-3">
        <div className="flex flex-col items-center gap-1 pt-1">
          <button
            type="button"
            className="inline-flex size-8 cursor-grab items-center justify-center rounded-lg text-subtle hover:bg-surface-3 hover:text-fg active:cursor-grabbing"
            aria-label={`${source.display_name} verschieben (ziehen oder Leertaste, dann Pfeiltasten)`}
            {...attributes}
            {...listeners}
          >
            <GripVertical className="size-4" aria-hidden />
          </button>
          <span className="text-xs font-semibold text-subtle tabular-nums">{index + 1}</span>
        </div>
        <div className="min-w-0 flex-1 space-y-3">
          <div className="flex flex-wrap items-start gap-2">
            <div className="min-w-0 flex-1">
              <SourceName source={source} />
              <p className="truncate text-xs text-subtle">{source.original_filename}</p>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {statusBadge}
              {transcriptBadge}
            </div>
            <div className="flex items-center gap-0.5">
              <IconButton label="Nach oben" size="sm" disabled={index === 0} onClick={() => onMove(-1)}>
                <ArrowUp className="size-4" aria-hidden />
              </IconButton>
              <IconButton label="Nach unten" size="sm" disabled={index === count - 1} onClick={() => onMove(1)}>
                <ArrowDown className="size-4" aria-hidden />
              </IconButton>
              <Menu>
                <MenuTrigger asChild>
                  <IconButton label={`Weitere Aktionen für ${source.display_name}`} size="sm">
                    <MoreHorizontal className="size-4" aria-hidden />
                  </IconButton>
                </MenuTrigger>
                <MenuContent>
                  <MenuItem icon={<RefreshCw className="size-4" aria-hidden />} onSelect={() => reanalyze.mutate()}>
                    Erneut analysieren
                  </MenuItem>
                  <MenuItem
                    icon={<RotateCcw className="size-4" aria-hidden />}
                    disabled={!ready || !source.rights_confirmed_at}
                    onSelect={onRetranscribe}
                  >
                    Neu transkribieren …
                  </MenuItem>
                  <MenuSeparator />
                  <MenuItem danger icon={<Trash2 className="size-4" aria-hidden />} onSelect={onDelete}>
                    Quelle löschen …
                  </MenuItem>
                </MenuContent>
              </Menu>
            </div>
          </div>

          {duplicateOf ? (
            <Notice tone="warning" icon={<AlertTriangle className="size-4" aria-hidden />} title="Doppelte Datei">
              Identisch mit „{duplicateOf.display_name}“ (gleiche Prüfsumme). Lösche eine der beiden, sonst wird der Inhalt doppelt
              ausgewertet.
            </Notice>
          ) : null}
          {source.status === 'error' ? (
            <ErrorBox message={source.error ?? 'Analyse fehlgeschlagen.'} hint="Datei prüfen und erneut analysieren." onRetry={() => reanalyze.mutate()} retryLabel="Erneut analysieren" compact />
          ) : null}
          <InlineJob job={analyzeJob} />

          <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
            <div>
              <dt className="text-xs text-subtle">Dauer</dt>
              <dd className="font-medium tabular-nums">{source.duration_s ? formatClock(source.duration_s) : '–'}</dd>
            </div>
            <div>
              <dt className="text-xs text-subtle">Format</dt>
              <dd className="font-medium">
                {source.ext.toUpperCase()} · {source.codec ?? '?'}
                {source.sample_rate ? ` · ${formatNumber(source.sample_rate / 1000, 1)} kHz` : ''}
                {source.channels ? ` · ${source.channels === 1 ? 'mono' : source.channels === 2 ? 'stereo' : `${source.channels} Kanäle`}` : ''}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-subtle">Größe</dt>
              <dd className="font-medium">
                {formatBytes(source.size_bytes)}
                {source.bit_rate ? ` · ${formatNumber(source.bit_rate / 1000)} kbit/s` : ''}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-subtle">Prüfsumme (SHA-256)</dt>
              <dd className="font-mono text-xs" title={source.sha256}>
                {shortHash(source.sha256)}
              </dd>
            </div>
          </dl>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              icon={<Play className="size-3.5" aria-hidden />}
              onClick={() => player.load(sourceTrack(source), { startAt: 0 })}
            >
              Anhören
            </Button>
            {source.chapters.length ? (
              <details className="group text-sm">
                <summary className="inline-flex list-none items-center gap-1.5 rounded-lg px-2 py-1 text-muted hover:bg-surface-2 hover:text-fg">
                  <ListMusic className="size-3.5" aria-hidden />
                  {source.chapters.length === 1 ? '1 Kapitel' : `${source.chapters.length} Kapitel`}
                </summary>
                <ol className="mt-2 space-y-1 rounded-xl border border-line bg-surface-2 p-2" data-testid="source-chapters">
                  {source.chapters.map((c) => (
                    <li key={c.idx}>
                      <button
                        type="button"
                        className="flex w-full items-center gap-3 rounded-lg px-2 py-1 text-left hover:bg-surface-3"
                        onClick={() => player.playAt(sourceTrack(source), c.start)}
                      >
                        <span className="w-14 text-xs text-muted tabular-nums">{formatClock(c.start)}</span>
                        <span className="flex-1 truncate">{c.title}</span>
                        <span className="text-xs text-subtle tabular-nums">{formatDuration(c.end - c.start)}</span>
                      </button>
                    </li>
                  ))}
                </ol>
              </details>
            ) : null}
          </div>
          <SourceWave source={source} />

          <div className="flex flex-wrap items-center gap-3">
            <span className="text-sm font-medium" id={`usage-${source.id}`}>
              Verwenden für
            </span>
            <Segmented
              label={`Verwendung von ${source.display_name}`}
              value={usageOf(source)}
              onChange={(v) => void setUsage(v)}
              size="sm"
              options={[
                { value: 'text', label: 'Text' },
                { value: 'voice', label: 'Stimme' },
                { value: 'both', label: 'Beides' },
              ]}
            />
            <span className="text-xs text-subtle">Text → Handlung & Serienbibel · Stimme → Sprecher & Hörproben</span>
          </div>
          {usageErr ? <ErrorBox error={usageErr} compact /> : null}

          <div
            className={cn(
              'rounded-xl border px-3 py-3',
              source.rights_confirmed_at ? 'border-success/35 bg-success-soft/50' : 'border-warning/40 bg-warning-soft/60',
            )}
          >
            <Checkbox
              checked={!!source.rights_confirmed_at}
              onCheckedChange={(v) => void setRights(v)}
              label={rightsStatement}
              testId={`rights-${source.id}`}
            />
            <p className="mt-1.5 pl-7 text-xs text-muted">
              {source.rights_confirmed_at
                ? `Bestätigt am ${formatDateTime(source.rights_confirmed_at)}.`
                : 'Ohne diese Bestätigung wird die Datei nicht verarbeitet.'}
            </p>
          </div>
        </div>
      </div>
    </li>
  )
}

function InterruptedUploads({ projectId, open, localIds }: { projectId: string; open: UploadInfo[]; localIds: Set<string> }) {
  const qc = useQueryClient()
  const discard = useMutation({
    mutationFn: (id: string) => sourceApi.abortUpload(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.uploads(projectId) }),
  })
  const list = open.filter((u) => !localIds.has(u.id))
  if (!list.length) return null
  return (
    <Notice tone="warning" icon={<AlertTriangle className="size-4" aria-hidden />} title="Unterbrochene Uploads">
      <p>Wähle dieselbe Datei erneut aus, um an der gespeicherten Stelle fortzusetzen.</p>
      <ul className="mt-2 space-y-1.5">
        {list.map((u) => (
          <li key={u.id} className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{u.filename}</span>
            <span className="text-xs text-muted">
              {formatBytes(u.offset)} von {formatBytes(u.size)} ({formatPercent((u.offset / Math.max(1, u.size)) * 100)})
            </span>
            <Button size="sm" variant="ghost" loading={discard.isPending && discard.variables === u.id} onClick={() => discard.mutate(u.id)}>
              Verwerfen
            </Button>
          </li>
        ))}
      </ul>
    </Notice>
  )
}

// ---------------------------------------------------------------------------- Schritt
export default function SourcesStep({ projectId, step }: StepProps) {
  const qc = useQueryClient()
  const toast = useToast()
  const navigate = useNavigate()
  const save = useSave()
  const { manager, items } = useUploads(projectId)
  const list = useQuery({ queryKey: qk.sources(projectId), queryFn: () => sourceApi.list(projectId) })
  const openUploads = useQuery({ queryKey: qk.uploads(projectId), queryFn: () => sourceApi.openUploads(projectId) })
  const analyze = useJobsOfKind(projectId, 'analyze_source')
  const [rejected, setRejected] = useState<string[]>([])
  const [toDelete, setToDelete] = useState<Source | null>(null)
  const [forceAsk, setForceAsk] = useState<{ message: string; sourceIds?: string[] } | null>(null)
  const [retranscribe, setRetranscribe] = useState<Source | null>(null)
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )
  const sources = useMemo(() => list.data?.sources ?? [], [list.data])
  const byId = useMemo(() => new Map(sources.map((s) => [s.id, s])), [sources])

  const addFiles = (files: File[]) => {
    const ok = files.filter((f) => isAllowedAudio(f.name))
    setRejected(files.filter((f) => !isAllowedAudio(f.name)).map((f) => f.name))
    if (ok.length) manager.add(ok)
  }

  const reorder = async (ids: string[]) => {
    qc.setQueryData<SourceList>(qk.sources(projectId), (prev) =>
      prev ? { ...prev, sources: ids.map((id) => prev.sources.find((s) => s.id === id)!).filter(Boolean) } : prev,
    )
    await save.run('order', async () => {
      try {
        await sourceApi.order(projectId, ids)
      } finally {
        void qc.invalidateQueries({ queryKey: qk.sources(projectId) })
      }
    })
  }
  const onDragEnd = (e: DragEndEvent) => {
    if (!e.over || e.active.id === e.over.id) return
    const ids = sources.map((s) => s.id)
    const from = ids.indexOf(String(e.active.id))
    const to = ids.indexOf(String(e.over.id))
    void reorder(arrayMove(ids, from, to))
  }

  const transcribe = useMutation({
    mutationFn: (opts: { force?: boolean; source_ids?: string[] }) => sourceApi.transcribe(projectId, opts),
    onSuccess: (jobs) => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      if (jobs.length) toast.success('Transkription gestartet', `${jobs.length} Quelle(n) werden transkribiert.`)
      else toast.info('Bereits transkribiert', 'Alle Quellen haben schon ein Transkript.')
      navigate(stepPath(projectId, 2))
    },
    onError: (err, vars) => {
      if (isApiError(err, 409) && !vars.force) setForceAsk({ message: err.message, sourceIds: vars.source_ids })
    },
  })

  const notReady = sources.filter((s) => s.status !== 'ready')
  const noRights = sources.filter((s) => !s.rights_confirmed_at)
  const blockReason = !sources.length
    ? 'Lade zuerst mindestens ein Hörbuch hoch.'
    : notReady.length
      ? `Analyse läuft noch: ${notReady.map((s) => s.display_name).join(', ')}`
      : noRights.length
        ? `Nutzungsrechte fehlen: ${noRights.map((s) => s.display_name).join(', ')}`
        : null
  const allTranscribed = sources.length > 0 && sources.every((s) => ['ready', 'approved', 'queued', 'running'].includes(s.transcript_status))
  const disk = list.data?.disk
  const pendingBytes = items.filter((i) => !['done', 'cancelled'].includes(i.state)).reduce((a, i) => a + (i.size - i.sent), 0)
  const lowSpace = disk ? disk.free < LOW_SPACE || disk.free < pendingBytes * 3 : false
  const localIds = new Set(items.map((i) => i.uploadId).filter(Boolean) as string[])

  const primary = allTranscribed ? (
    <Button variant="primary" size="lg" iconRight={<ArrowRight className="size-4" aria-hidden />} onClick={() => navigate(stepPath(projectId, 2))}>
      Weiter zum Transkript
    </Button>
  ) : (
    <Button
      variant="primary"
      size="lg"
      disabled={!!blockReason}
      loading={transcribe.isPending}
      onClick={() => transcribe.mutate({})}
      iconRight={<ArrowRight className="size-4" aria-hidden />}
    >
      Transkription starten
    </Button>
  )

  return (
    <div className="space-y-6">
      <StepHeader n={1} info={step} projectId={projectId} actions={primary}>
        Lade die Hörbücher oder Hörspiele hoch, aus denen die Fortsetzung entstehen soll. Lege die Reihenfolge fest, wähle, ob eine
        Quelle für Text, Stimmen oder beides genutzt wird, und bestätige die Nutzungsrechte je Datei.
      </StepHeader>
      {blockReason && sources.length ? <p className="text-sm text-muted" data-testid="block-reason">{blockReason}</p> : null}
      {transcribe.error && !isApiError(transcribe.error, 409) ? <ErrorBox error={transcribe.error} onRetry={() => transcribe.mutate({})} /> : null}

      <DropZone onFiles={addFiles} />
      {rejected.length ? (
        <ErrorBox
          message={`Nicht unterstützt: ${rejected.join(', ')}`}
          hint={`Erlaubt sind ${AUDIO_EXTENSIONS.map((e) => e.toUpperCase()).join(', ')} ohne Kopierschutz.`}
          compact
        />
      ) : null}
      {lowSpace && disk ? (
        <Notice tone="warning" icon={<HardDrive className="size-4" aria-hidden />} title="Wenig freier Speicher">
          Frei: {formatBytes(disk.free)}. Für jede Quelle wird etwa das Dreifache ihrer Größe benötigt (Original, Upload, Analysefassung).
        </Notice>
      ) : null}
      {openUploads.data ? <InterruptedUploads projectId={projectId} open={openUploads.data} localIds={localIds} /> : null}
      {items.length ? (
        <section aria-label="Uploads">
          <ul className="space-y-2">
            {items.map((it) => (
              <UploadRow
                key={it.key}
                item={it}
                onPause={() => manager.pause(it.key)}
                onResume={() => manager.resume(it.key)}
                onCancel={() => void manager.cancel(it.key).then(() => qc.invalidateQueries({ queryKey: qk.uploads(projectId) }))}
                onDismiss={() => manager.dismiss(it.key)}
              />
            ))}
          </ul>
        </section>
      ) : null}

      <section aria-labelledby="sources-title" className="space-y-3">
        <div className="flex items-baseline justify-between gap-3">
          <h2 id="sources-title" className="font-display text-xl font-semibold">
            Quellen {sources.length ? <span className="text-base text-muted">({sources.length})</span> : null}
          </h2>
          {disk ? <span className="text-xs text-subtle">Frei: {formatBytes(disk.free)}</span> : null}
        </div>
        {list.isPending ? <Spinner label="Quellen werden geladen …" /> : null}
        {list.error ? <ErrorBox error={list.error} onRetry={() => void list.refetch()} /> : null}
        {list.data && !sources.length && !items.length ? (
          <EmptyState icon={<FileAudio className="size-8" aria-hidden />} title="Noch keine Quellen">
            Ziehe deine Hörbuchdateien in das Feld oben oder wähle sie aus.
          </EmptyState>
        ) : null}
        <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
          <SortableContext items={sources.map((s) => s.id)} strategy={verticalListSortingStrategy}>
            <ol className="space-y-4" aria-label="Quellen in Reihenfolge">
              {sources.map((s, i) => (
                <SourceCard
                  key={s.id}
                  source={s}
                  index={i}
                  count={sources.length}
                  rightsStatement={list.data?.rights_statement ?? ''}
                  duplicateOf={s.duplicate_of_id ? byId.get(s.duplicate_of_id) : undefined}
                  analyzeJob={analyze.all.find((j) => j.params.source_id === s.id) ?? null}
                  onMove={(dir) => {
                    const ids = sources.map((x) => x.id)
                    void reorder(arrayMove(ids, i, i + dir))
                  }}
                  onDelete={() => setToDelete(s)}
                  onRetranscribe={() => setRetranscribe(s)}
                />
              ))}
            </ol>
          </SortableContext>
        </DndContext>
      </section>

      <ConfirmDialog
        open={!!toDelete}
        onOpenChange={(o) => !o && setToDelete(null)}
        title={`„${toDelete?.display_name ?? ''}“ löschen?`}
        confirmLabel="Quelle löschen"
        danger
        onConfirm={async () => {
          if (!toDelete) return
          await sourceApi.remove(toDelete.id)
          await qc.invalidateQueries({ queryKey: ['p', projectId] })
        }}
      >
        <p>Die Originaldatei, ihre Analyse, das Transkript sowie daraus erkannte Sprecher und Hörproben werden gelöscht.</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={!!forceAsk}
        onOpenChange={(o) => !o && setForceAsk(null)}
        title="Bearbeitete Abschnitte überschreiben?"
        confirmLabel="Überschreiben und neu transkribieren"
        danger
        onConfirm={() => transcribe.mutateAsync({ force: true, source_ids: forceAsk?.sourceIds })}
      >
        <p>{forceAsk?.message}</p>
        <p>Eine neue Transkription ersetzt deine manuellen Korrekturen in dieser Quelle.</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={!!retranscribe}
        onOpenChange={(o) => !o && setRetranscribe(null)}
        title={`„${retranscribe?.display_name ?? ''}“ neu transkribieren?`}
        confirmLabel="Neu transkribieren"
        danger
        onConfirm={() => transcribe.mutateAsync({ force: true, source_ids: retranscribe ? [retranscribe.id] : undefined })}
      >
        <p>Das vorhandene Transkript wird ersetzt – auch manuell korrigierte Abschnitte und eine Freigabe.</p>
      </ConfirmDialog>
    </div>
  )
}
