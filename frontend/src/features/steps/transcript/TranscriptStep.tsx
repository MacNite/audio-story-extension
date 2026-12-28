import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Download,
  FileSearch,
  Merge,
  Pencil,
  Play,
  Scissors,
  Search,
  ShieldCheck,
  Undo2,
  Unlock,
  X,
} from 'lucide-react'
import { memo, useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { isApiError } from '../../../api/client'
import { sourceApi, speakerApi, transcriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Segment, Source, Transcript, Word } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { usePlayer, usePlayerTime } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { Dialog } from '../../../components/ui/Dialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Input, Select, Switch, Textarea } from '../../../components/ui/Field'
import { Menu, MenuContent, MenuItem, MenuTrigger } from '../../../components/ui/Menu'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { isActive, useJobsOfKind } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { useWindowedList } from '../../../hooks/useWindowedList'
import { cn } from '../../../lib/cn'
import { formatClock, formatNumber, plural } from '../../../lib/format'
import { StepHeader } from '../../project/StepHeader'
import type { StepProps } from '../../project/stepProps'
import { stepPath } from '../../project/steps'
import { findSegmentAt, sourceTrack } from '../common'

const UNCERTAIN_P = 0.5
/** Ab so vielen Abschnitten wird die Liste gefenstert gerendert (nur sichtbare Zeilen plus Puffer). */
const VIRTUALIZE_FROM = 200

/** Grobe Höhenschätzung einer noch nicht gemessenen Zeile (wird nach dem Rendern durch die Messung ersetzt). */
function estimateSegmentHeight(seg: Segment, listWidth: number): number {
  const width = listWidth || 720
  const narrow = width < 600 // Aktionen stehen dann in einer eigenen Zeile
  const textWidth = Math.max(160, width - (narrow ? 110 : 180))
  const perLine = Math.max(20, Math.floor(textWidth / 7.8))
  const lines = Math.max(1, Math.ceil(seg.text.length / perLine))
  const badges = seg.edited || seg.uncertain || seg.speaker_overlap || seg.speaker_ambiguous
  return Math.max(64, 26 + lines * 25 + (badges ? 26 : 4) + (narrow ? 36 : 0))
}

type SpeakerLook = { name: string; color: string }

function transcriptBadge(s: Source) {
  switch (s.transcript_status) {
    case 'approved':
      return <Badge tone="success" icon={<ShieldCheck className="size-3" aria-hidden />}>Freigegeben</Badge>
    case 'ready':
      return <Badge tone="warning">Zu prüfen</Badge>
    case 'queued':
    case 'running':
      return <Badge tone="info">Läuft</Badge>
    case 'error':
      return <Badge tone="danger">Fehler</Badge>
    default:
      return <Badge>Kein Transkript</Badge>
  }
}

// ---------------------------------------------------------------------------- Wörter
function Words({
  words,
  text,
  activeWord,
  onSeek,
}: {
  words: Word[]
  text: string
  activeWord: number
  onSeek: (t: number) => void
}) {
  // Nach manueller Bearbeitung passen Wörter nicht mehr zum Text → Text anzeigen
  const joined = words.map((w) => w.w.trim()).join(' ')
  if (!words.length || joined.replace(/\s+/g, ' ') !== text.replace(/\s+/g, ' ').trim()) {
    return <span>{text}</span>
  }
  return (
    <>
      {words.map((w, i) => {
        const uncertain = w.p != null && w.p < UNCERTAIN_P
        return (
          <span key={i}>
            <span
              role="button"
              tabIndex={-1}
              onClick={(e) => {
                e.stopPropagation()
                onSeek(w.s)
              }}
              title={uncertain ? `Unsicher erkannt (${Math.round((w.p ?? 0) * 100)} %) – bei ${formatClock(w.s)}` : formatClock(w.s)}
              className={cn(
                'cursor-pointer rounded-sm transition-colors hover:bg-accent-soft',
                uncertain && 'hw-word-uncertain',
                i === activeWord && 'bg-accent/25 text-fg',
              )}
              data-uncertain={uncertain || undefined}
            >
              {w.w.trim()}
            </span>{' '}
          </span>
        )
      })}
    </>
  )
}

function ActiveWords({ seg, onSeek }: { seg: Segment; onSeek: (t: number) => void }) {
  const t = usePlayerTime()
  let idx = -1
  for (let i = 0; i < seg.words.length; i++) {
    if (seg.words[i].s <= t) idx = i
    else break
  }
  return <Words words={seg.words} text={seg.text} activeWord={idx} onSeek={onSeek} />
}

// ---------------------------------------------------------------------------- Abschnitt
interface RowProps {
  seg: Segment
  active: boolean
  focused: boolean
  editing: boolean
  readOnly: boolean
  isLast: boolean
  /** Nur in gefensterten Listen: Position und Gesamtzahl für Screenreader; Sprünge scrollen dann sofort */
  posInSet?: number
  setSize?: number
  speaker: SpeakerLook | undefined
  onSeek: (t: number, segEnd?: number) => void
  onEdit: (id: string | null) => void
  onSaveText: (seg: Segment, text: string) => Promise<boolean>
  onSplit: (seg: Segment, offset: number) => Promise<void>
  onMerge: (seg: Segment) => void
}

const SegmentRow = memo(function SegmentRow({
  seg,
  active,
  focused,
  editing,
  readOnly,
  isLast,
  posInSet,
  setSize,
  speaker,
  onSeek,
  onEdit,
  onSaveText,
  onSplit,
  onMerge,
}: RowProps) {
  const ref = useRef<HTMLLIElement>(null)
  const isVirtual = setSize !== undefined
  useEffect(() => {
    if (!focused) return
    const el = ref.current
    if (!isVirtual) {
      el?.scrollIntoView({ block: 'center', behavior: 'smooth' })
      return
    }
    // Gefenstert: Die Zeile steht an ihrer berechneten Stelle. Sofort hinscrollen und, sobald die
    // Nachbarzeilen gemessen sind (Platzhalter angepasst), noch einmal nachjustieren.
    el?.scrollIntoView({ block: 'center' })
    const id = window.setTimeout(() => el?.scrollIntoView({ block: 'center' }), 160)
    return () => window.clearTimeout(id)
  }, [focused, isVirtual])
  const uncertainWords = seg.words.filter((w) => w.p != null && w.p < UNCERTAIN_P).length
  return (
    <li
      ref={ref}
      id={`abschnitt-${seg.id}`}
      data-testid="segment"
      data-segment-id={seg.id}
      data-active={active || undefined}
      aria-posinset={posInSet}
      aria-setsize={setSize}
      className={cn(
        'group relative grid grid-cols-[4.5rem_1fr] gap-x-3 rounded-xl border px-3 py-2.5 transition-colors sm:grid-cols-[5.5rem_1fr_auto]',
        active ? 'border-accent/50 bg-accent-soft/60' : 'border-transparent hover:border-line hover:bg-surface-2',
        focused && 'ring-2 ring-focus',
      )}
    >
      <div className="flex flex-col items-start gap-1">
        <button
          type="button"
          onClick={() => onSeek(seg.start)}
          className="inline-flex items-center gap-1 rounded-md px-1 py-0.5 font-mono text-xs text-muted tabular-nums hover:bg-surface-3 hover:text-fg"
          aria-label={`Ab ${formatClock(seg.start)} abspielen`}
        >
          <Play className="size-3" aria-hidden />
          {formatClock(seg.start)}
        </button>
        {speaker ? (
          <span className="inline-flex max-w-full items-center gap-1 truncate text-[0.7rem] font-medium text-muted" title={`Sprecher: ${speaker.name}`}>
            <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: speaker.color }} aria-hidden />
            <span className="truncate">{speaker.name}</span>
          </span>
        ) : null}
      </div>
      <div className="min-w-0">
        {editing ? (
          <SegmentEditor seg={seg} onClose={() => onEdit(null)} onSave={onSaveText} onSplit={onSplit} />
        ) : (
          <p
            className={cn('text-[0.97rem] leading-relaxed', !readOnly && 'cursor-text')}
            onDoubleClick={() => !readOnly && onEdit(seg.id)}
          >
            {active ? <ActiveWords seg={seg} onSeek={onSeek} /> : <Words words={seg.words} text={seg.text} activeWord={-1} onSeek={onSeek} />}
          </p>
        )}
        <div className="mt-1 flex flex-wrap gap-1.5">
          {seg.edited ? <Badge tone="info" icon={<Pencil className="size-3" aria-hidden />}>Bearbeitet</Badge> : null}
          {seg.uncertain ? (
            <Badge tone="warning" icon={<AlertTriangle className="size-3" aria-hidden />}>
              {uncertainWords ? plural(uncertainWords, 'unsicheres Wort', 'unsichere Wörter') : 'Unsicher'}
            </Badge>
          ) : null}
          {seg.speaker_overlap ? <Badge tone="warning">Überlappung</Badge> : null}
          {seg.speaker_ambiguous ? <Badge tone="warning">Sprecher unklar</Badge> : null}
        </div>
      </div>
      {!editing ? (
        <div className="col-span-2 mt-1 flex gap-1 sm:col-span-1 sm:mt-0 sm:flex-col sm:opacity-60 sm:group-focus-within:opacity-100 sm:group-hover:opacity-100">
          <IconButton
            size="sm"
            label="Abschnitt bearbeiten"
            disabled={readOnly}
            onClick={() => onEdit(seg.id)}
          >
            <Pencil className="size-3.5" aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            label="Mit nächstem Abschnitt zusammenfügen"
            disabled={readOnly || isLast}
            onClick={() => onMerge(seg)}
          >
            <Merge className="size-3.5" aria-hidden />
          </IconButton>
        </div>
      ) : null}
    </li>
  )
})

function SegmentEditor({
  seg,
  onClose,
  onSave,
  onSplit,
}: {
  seg: Segment
  onClose: () => void
  onSave: (seg: Segment, text: string) => Promise<boolean>
  onSplit: (seg: Segment, offset: number) => Promise<void>
}) {
  const [text, setText] = useState(seg.text)
  const [busy, setBusy] = useState(false)
  const areaRef = useRef<HTMLTextAreaElement>(null)
  const timer = useRef<number | null>(null)
  const saved = useRef(seg.text)
  const latest = useRef(seg.text)

  const flush = useCallback(async () => {
    if (timer.current) {
      window.clearTimeout(timer.current)
      timer.current = null
    }
    const value = latest.current.trim()
    if (!value || value === saved.current) return true
    const ok = await onSave(seg, value)
    if (ok) saved.current = value
    return ok
  }, [onSave, seg])

  useEffect(() => {
    areaRef.current?.focus()
    const el = areaRef.current
    if (el) el.setSelectionRange(el.value.length, el.value.length)
  }, [])
  useEffect(
    () => () => {
      if (timer.current) {
        window.clearTimeout(timer.current)
        void flush()
      }
    },
    [flush],
  )

  const schedule = (v: string) => {
    setText(v)
    latest.current = v
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      timer.current = null
      void flush()
    }, 900)
  }

  const split = async () => {
    const el = areaRef.current
    if (!el) return
    const offset = el.selectionStart
    setBusy(true)
    try {
      if (await flush()) await onSplit(seg, offset)
    } finally {
      setBusy(false)
    }
  }

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      void flush().then(onClose)
    } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault()
      void split()
    }
  }

  const empty = !text.trim()
  return (
    <div className="space-y-2">
      <Textarea
        ref={areaRef}
        value={text}
        onChange={(e) => schedule(e.target.value)}
        onBlur={() => void flush()}
        onKeyDown={onKey}
        rows={Math.max(2, Math.ceil(text.length / 90))}
        aria-label={`Text des Abschnitts ab ${formatClock(seg.start)}`}
        aria-invalid={empty || undefined}
        data-testid="segment-editor"
      />
      {empty ? (
        <p className="text-xs text-danger">Der Text darf nicht leer sein. Nutze „Zusammenfügen“, um Abschnitte zu entfernen.</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" icon={<Scissors className="size-3.5" aria-hidden />} onClick={() => void split()} loading={busy}>
          Am Cursor teilen
        </Button>
        <Button size="sm" variant="ghost" onClick={() => void flush().then(onClose)}>
          Fertig
        </Button>
        <span className="text-xs text-subtle">Wird automatisch gespeichert · Strg+Enter teilt · Esc schließt</span>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------- Liste
function SegmentList({
  projectId,
  source,
  transcript,
  speakers,
  focusId,
  readOnly,
}: {
  projectId: string
  source: Source
  transcript: Transcript
  speakers: Map<string, SpeakerLook>
  focusId: string | null
  readOnly: boolean
}) {
  const qc = useQueryClient()
  const save = useSave()
  const toast = useToast()
  const player = usePlayer()
  const t = usePlayerTime()
  const [editing, setEditing] = useState<string | null>(null)
  const [follow, setFollow] = useState(true)
  const segs = transcript.segments
  const trackId = `source:${source.id}`
  const current = player.isCurrent(trackId)
  const activeIdx = current ? findSegmentAt(segs, t) : -1
  const activeId = activeIdx >= 0 ? segs[activeIdx].id : null
  // Zeile mit Tastaturfokus: bleibt eingehängt, auch wenn sie aus dem sichtbaren Fenster scrollt
  const [focusedRow, setFocusedRow] = useState<string | null>(null)
  const keys = useMemo(() => segs.map((s) => s.id), [segs])
  const estimate = useCallback((i: number, width: number) => estimateSegmentHeight(segs[i], width), [segs])
  const listRef = useRef<HTMLOListElement>(null)
  const list = useWindowedList({
    listRef,
    keys,
    enabled: segs.length >= VIRTUALIZE_FROM,
    estimate,
    // Nie aushängen: Bearbeitung (ungespeicherte Eingabe), Fokus, Sprungziel, aktuelle Abspielstelle
    pinned: [editing, focusedRow, focusId, activeId],
    rowKeyAttribute: 'data-segment-id',
  })

  useEffect(() => {
    if (!follow || !activeId || !player.playing || editing) return
    const el = document.getElementById(`abschnitt-${activeId}`)
    el?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [activeId, follow, player.playing, editing])

  const refresh = useCallback(() => {
    void qc.invalidateQueries({ queryKey: qk.transcriptAll(projectId, source.id) })
    void qc.invalidateQueries({ queryKey: qk.sources(projectId) })
    void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
  }, [qc, projectId, source.id])

  const onSeek = useCallback(
    (time: number) => {
      player.playAt(sourceTrack(source), time)
    },
    [player, source],
  )

  const onSaveText = useCallback(
    async (seg: Segment, text: string) => {
      const res = await save.run(`segment:${seg.id}`, async () => {
        const updated = await transcriptApi.patchSegment(seg.id, { text })
        qc.setQueriesData<Transcript>({ queryKey: qk.transcriptAll(projectId, source.id) }, (prev) =>
          prev ? { ...prev, segments: prev.segments.map((s) => (s.id === updated.id ? updated : s)), undo_available: prev.undo_available + 1 } : prev,
        )
        void qc.invalidateQueries({ queryKey: qk.sources(projectId) })
        void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
        return true
      })
      return res === true
    },
    [save, qc, projectId, source.id],
  )

  const onSplit = useCallback(
    async (seg: Segment, offset: number) => {
      try {
        await transcriptApi.split(seg.id, offset)
        setEditing(null)
        refresh()
      } catch (err) {
        toast.error(isApiError(err) ? err.message : 'Teilen fehlgeschlagen', isApiError(err) ? err.hint : null)
      }
    },
    [refresh, toast],
  )

  const onMerge = useCallback(
    async (seg: Segment) => {
      try {
        await transcriptApi.mergeNext(seg.id)
        refresh()
      } catch (err) {
        toast.error(isApiError(err) ? err.message : 'Zusammenfügen fehlgeschlagen', isApiError(err) ? err.hint : null)
      }
    },
    [refresh, toast],
  )

  const lastInChapter = useMemo(() => {
    const set = new Set<string>()
    for (let i = 0; i < segs.length; i++) {
      if (i === segs.length - 1 || segs[i + 1].chapter_idx !== segs[i].chapter_idx) set.add(segs[i].id)
    }
    return set
  }, [segs])

  return (
    <div className="space-y-2">
      <div className="flex justify-end">
        <Switch checked={follow} onCheckedChange={setFollow} label="Beim Abspielen mitlaufen" />
      </div>
      <ol
        ref={listRef}
        className={list.virtual ? 'flex flex-col gap-1' : 'space-y-1'}
        aria-label={`Abschnitte von ${source.display_name}`}
        onFocus={(e) => setFocusedRow(e.target.closest('[data-segment-id]')?.getAttribute('data-segment-id') ?? null)}
        onBlur={(e) => {
          if (!(e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget))) setFocusedRow(null)
        }}
      >
        {list.items.map((item) => {
          if (item.kind === 'spacer') return <li key={item.key} aria-hidden="true" className="shrink-0" style={{ height: item.height }} />
          const seg = segs[item.index]
          return (
            <SegmentRow
              key={seg.id}
              seg={seg}
              active={seg.id === activeId}
              focused={seg.id === focusId}
              editing={seg.id === editing}
              readOnly={readOnly}
              isLast={lastInChapter.has(seg.id)}
              posInSet={list.virtual ? item.index + 1 : undefined}
              setSize={list.virtual ? segs.length : undefined}
              speaker={seg.speaker_id ? speakers.get(seg.speaker_id) : undefined}
              onSeek={onSeek}
              onEdit={setEditing}
              onSaveText={onSaveText}
              onSplit={onSplit}
              onMerge={onMerge}
            />
          )
        })}
      </ol>
    </div>
  )
}

// ---------------------------------------------------------------------------- Nahtstellen
function BoundaryDialog({
  projectId,
  source,
  open,
  onOpenChange,
  onJump,
}: {
  projectId: string
  source: Source
  open: boolean
  onOpenChange: (o: boolean) => void
  onJump: (segmentId: string, at: number) => void
}) {
  const q = useQuery({
    queryKey: qk.boundary(projectId, source.id),
    queryFn: () => transcriptApi.boundaryCheck(source.id),
    enabled: open,
  })
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Nahtstellen prüfen" size="lg" testId="boundary-dialog"
      description="Lange Hörbücher werden in Teilstücken transkribiert. Hier siehst du Stellen, an denen Wörter doppelt vorkommen, sich Abschnitte überlappen oder eine lange Lücke auf fehlende Wörter hindeutet.">
      {q.isPending ? <Spinner label="Prüfe Nahtstellen …" /> : null}
      {q.error ? <ErrorBox error={q.error} onRetry={() => void q.refetch()} /> : null}
      {q.data ? (
        q.data.issues.length ? (
          <ul className="space-y-2">
            {q.data.issues.map((i, n) => (
              <li key={`${i.segment_id}-${n}`} className="flex items-center gap-3 rounded-xl border border-line px-3 py-2">
                <AlertTriangle className="size-4 text-warning" aria-hidden />
                <div className="min-w-0 flex-1 text-sm">
                  <p className="font-medium">
                    {i.kind} bei {formatClock(i.at)}
                  </p>
                  {i.words ? <p className="text-muted">Wörter: „{i.words}“</p> : null}
                  {i.gap ? <p className="text-muted">Lücke: {formatNumber(i.gap, 1)} s</p> : null}
                </div>
                <Button size="sm" variant="secondary" onClick={() => onJump(i.segment_id, i.at)}>
                  Zur Stelle
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <Notice tone="success" icon={<CheckCircle2 className="size-4" aria-hidden />}>
            {q.data.checked} Abschnitte geprüft – keine Auffälligkeiten an den Nahtstellen.
          </Notice>
        )
      ) : null}
    </Dialog>
  )
}

// ---------------------------------------------------------------------------- Quelle
function SourceTranscript({
  projectId,
  source,
  chapter,
  setChapter,
  focusId,
  setFocus,
  speakers,
}: {
  projectId: string
  source: Source
  chapter: number | null
  setChapter: (c: number | null) => void
  focusId: string | null
  setFocus: (id: string | null) => void
  speakers: Map<string, SpeakerLook>
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const player = usePlayer()
  const [boundary, setBoundary] = useState(false)
  const [approveAsk, setApproveAsk] = useState(false)
  const hasChapters = source.chapters.length > 1
  const effChapter = hasChapters ? (chapter ?? 0) : null
  const transcribeJob = useJobsOfKind(projectId, 'transcribe', (j) => j.params.source_id === source.id)
  const tq = useQuery({
    queryKey: qk.transcript(projectId, source.id, effChapter),
    queryFn: () => transcriptApi.get(source.id, effChapter),
    enabled: ['ready', 'approved'].includes(source.transcript_status),
  })
  const approved = source.transcript_status === 'approved'
  const tr = tq.data

  const after = () => {
    void qc.invalidateQueries({ queryKey: qk.transcriptAll(projectId, source.id) })
    void qc.invalidateQueries({ queryKey: qk.sources(projectId) })
    void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
    void qc.invalidateQueries({ queryKey: qk.project(projectId) })
  }
  const undo = useMutation({
    mutationFn: () => transcriptApi.undo(source.id),
    onSuccess: () => {
      toast.info('Rückgängig gemacht')
      after()
    },
    onError: (e) => toast.error(isApiError(e) ? e.message : 'Rückgängig fehlgeschlagen', isApiError(e) ? e.hint : null),
  })
  const approve = useMutation({ mutationFn: () => transcriptApi.approve(source.id), onSuccess: after })
  const reopen = useMutation({ mutationFn: () => transcriptApi.reopen(source.id), onSuccess: after })

  const jumpTo = (segId: string, at: number) => {
    setBoundary(false)
    setFocus(segId)
    player.playAt(sourceTrack(source), at)
  }

  const nextUncertain = () => {
    if (!tr) return
    const list = tr.segments
    const start = focusId ? list.findIndex((s) => s.id === focusId) + 1 : 0
    const found = [...list.slice(start), ...list.slice(0, start)].find((s) => s.uncertain)
    if (found) {
      setFocus(found.id)
      player.playAt(sourceTrack(source), found.start, found.end)
    }
  }

  const job = transcribeJob.active ?? (transcribeJob.latest?.status === 'failed' ? transcribeJob.latest : null)

  if (!['ready', 'approved'].includes(source.transcript_status)) {
    return (
      <div className="space-y-4">
        {job ? <InlineJob job={job} /> : null}
        {!job || !isActive(job) ? (
          <EmptyState icon={<FileSearch className="size-8" aria-hidden />} title="Noch kein Transkript">
            {source.transcript_status === 'error'
              ? 'Die Transkription dieser Quelle ist fehlgeschlagen. Starte sie in Schritt 1 erneut.'
              : 'Starte die Transkription in Schritt 1 („Quellen“).'}
          </EmptyState>
        ) : null}
      </div>
    )
  }

  return (
    <div className="space-y-4" data-testid="source-transcript" data-source-id={source.id}>
      <div className="flex flex-wrap items-center gap-2">
        {hasChapters ? (
          <label className="flex items-center gap-2 text-sm">
            <span className="text-muted">Kapitel</span>
            <Select
              value={String(effChapter ?? 0)}
              onChange={(e) => {
                const c = Number(e.target.value)
                setChapter(c)
                const ch = source.chapters.find((x) => x.idx === c)
                if (ch && player.isCurrent(`source:${source.id}`)) player.seek(ch.start)
              }}
              className="w-auto py-1.5"
              aria-label="Kapitel wählen"
            >
              {source.chapters.map((c) => (
                <option key={c.idx} value={c.idx}>
                  {c.idx + 1}. {c.title} ({formatClock(c.start)})
                </option>
              ))}
            </Select>
          </label>
        ) : null}
        <Button
          size="sm"
          variant="secondary"
          icon={<Play className="size-3.5" aria-hidden />}
          onClick={() => {
            const ch = hasChapters ? source.chapters.find((c) => c.idx === effChapter) : null
            player.playAt(sourceTrack(source), ch?.start ?? 0)
          }}
        >
          {hasChapters ? 'Kapitel anhören' : 'Anhören'}
        </Button>
        <div className="flex-1" />
        <Button
          size="sm"
          variant="ghost"
          icon={<Undo2 className="size-3.5" aria-hidden />}
          disabled={!tr?.undo_available || approved}
          loading={undo.isPending}
          onClick={() => undo.mutate()}
          title="Letzte Änderung (Bearbeiten, Teilen, Zusammenfügen) rückgängig machen"
        >
          Rückgängig{tr?.undo_available ? ` (${tr.undo_available})` : ''}
        </Button>
        <Button size="sm" variant="ghost" icon={<FileSearch className="size-3.5" aria-hidden />} onClick={() => setBoundary(true)}>
          Nahtstellen prüfen
        </Button>
        <Menu>
          <MenuTrigger asChild>
            <Button size="sm" variant="ghost" icon={<Download className="size-3.5" aria-hidden />}>
              Exportieren
            </Button>
          </MenuTrigger>
          <MenuContent>
            {(['txt', 'srt', 'json'] as const).map((f) => (
              <MenuItem key={f} onSelect={() => window.open(transcriptApi.exportUrl(source.id, f), '_self')}>
                {f === 'txt' ? 'Text (TXT)' : f === 'srt' ? 'Untertitel (SRT)' : 'Daten (JSON)'}
              </MenuItem>
            ))}
          </MenuContent>
        </Menu>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-surface-1 px-4 py-3">
        {approved ? (
          <>
            <ShieldCheck className="size-5 text-success" aria-hidden />
            <p className="flex-1 text-sm">
              <span className="font-semibold">Transkript freigegeben.</span>{' '}
              <span className="text-muted">Zum Bearbeiten erneut öffnen – die Freigabe wird dann aufgehoben.</span>
            </p>
            <Button size="sm" variant="secondary" icon={<Unlock className="size-3.5" aria-hidden />} loading={reopen.isPending} onClick={() => reopen.mutate()}>
              Erneut öffnen
            </Button>
          </>
        ) : (
          <>
            <AlertTriangle className="size-5 text-warning" aria-hidden />
            <p className="flex-1 text-sm">
              {tr && tr.uncertain_count > 0 ? (
                <>
                  <span className="font-semibold">{plural(tr.uncertain_count, 'unsichere Stelle', 'unsichere Stellen')}</span>{' '}
                  <span className="text-muted">in der ganzen Quelle – markiert und anklickbar.</span>
                </>
              ) : (
                <span className="text-muted">Prüfe das Transkript und gib es frei, wenn es stimmt.</span>
              )}
            </p>
            {tr && tr.segments.some((s) => s.uncertain) ? (
              <Button size="sm" variant="ghost" onClick={nextUncertain}>
                Nächste unsichere Stelle
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="secondary"
              icon={<CheckCircle2 className="size-3.5" aria-hidden />}
              loading={approve.isPending}
              onClick={() => (tr && tr.uncertain_count > 0 ? setApproveAsk(true) : approve.mutate())}
              data-testid="approve-transcript"
            >
              Transkript freigeben
            </Button>
          </>
        )}
      </div>
      {approve.error ? <ErrorBox error={approve.error} compact onRetry={() => approve.mutate()} /> : null}
      {reopen.error ? <ErrorBox error={reopen.error} compact /> : null}

      {tq.isPending ? <Spinner label="Transkript wird geladen …" /> : null}
      {tq.error ? <ErrorBox error={tq.error} onRetry={() => void tq.refetch()} /> : null}
      {tr ? (
        tr.segments.length ? (
          <SegmentList projectId={projectId} source={source} transcript={tr} speakers={speakers} focusId={focusId} readOnly={approved} />
        ) : (
          <EmptyState title="Keine Abschnitte">In diesem Kapitel wurde keine Sprache erkannt.</EmptyState>
        )
      ) : null}

      <BoundaryDialog projectId={projectId} source={source} open={boundary} onOpenChange={setBoundary} onJump={jumpTo} />
      <ConfirmDialog
        open={approveAsk}
        onOpenChange={setApproveAsk}
        title="Trotz unsicherer Stellen freigeben?"
        confirmLabel="Freigeben"
        onConfirm={() => approve.mutateAsync()}
      >
        <p>
          Im Transkript gibt es noch {plural(tr?.uncertain_count ?? 0, 'unsichere Stelle', 'unsichere Stellen')}. Freigegebene
          Transkripte bilden die Grundlage für Serienbibel und Skript.
        </p>
      </ConfirmDialog>
    </div>
  )
}

// ---------------------------------------------------------------------------- Suche
function TranscriptSearch({
  projectId,
  onOpen,
}: {
  projectId: string
  onOpen: (seg: Segment) => void
}) {
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  useEffect(() => {
    const id = window.setTimeout(() => setQ(text.trim()), 300)
    return () => window.clearTimeout(id)
  }, [text])
  const res = useQuery({
    queryKey: qk.search(projectId, q),
    queryFn: () => transcriptApi.search(projectId, q),
    enabled: q.length >= 2,
  })
  return (
    <section aria-label="Transkripte durchsuchen" className="space-y-2">
      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-subtle" aria-hidden />
        <Input
          type="search"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="In allen Transkripten suchen …"
          aria-label="In allen Transkripten suchen"
          className="pl-9"
        />
        {text ? (
          <button
            type="button"
            className="absolute top-1/2 right-2 -translate-y-1/2 rounded-md p-1 text-muted hover:text-fg"
            aria-label="Suche leeren"
            onClick={() => setText('')}
          >
            <X className="size-4" aria-hidden />
          </button>
        ) : null}
      </div>
      {q.length >= 2 ? (
        <div className="rounded-xl border border-line bg-surface-1" data-testid="search-results">
          {res.isPending ? <Spinner label="Suche …" className="p-3" /> : null}
          {res.error ? <ErrorBox error={res.error} compact /> : null}
          {res.data ? (
            res.data.length ? (
              <ul className="hw-scroll max-h-72 divide-y divide-line overflow-y-auto" aria-label="Suchergebnisse">
                {res.data.map((s) => (
                  <li key={s.id}>
                    <button
                      type="button"
                      className="flex w-full gap-3 px-3 py-2 text-left text-sm hover:bg-surface-2"
                      onClick={() => onOpen(s)}
                    >
                      <span className="w-14 shrink-0 font-mono text-xs text-muted tabular-nums">{formatClock(s.start)}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block text-xs text-subtle">{s.source_name}</span>
                        <Highlight text={s.text} q={q} />
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="p-3 text-sm text-muted">Keine Treffer für „{q}“.</p>
            )
          ) : null}
          {res.data && res.data.length >= 200 ? <p className="border-t border-line p-2 text-xs text-subtle">Nur die ersten 200 Treffer.</p> : null}
        </div>
      ) : null}
    </section>
  )
}

function Highlight({ text, q }: { text: string; q: string }) {
  const i = text.toLowerCase().indexOf(q.toLowerCase())
  if (i < 0) return <span>{text}</span>
  return (
    <span>
      {text.slice(0, i)}
      <mark className="rounded bg-accent-soft px-0.5 text-fg">{text.slice(i, i + q.length)}</mark>
      {text.slice(i + q.length)}
    </span>
  )
}

// ---------------------------------------------------------------------------- Schritt
export default function TranscriptStep({ projectId, step }: StepProps) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const player = usePlayer()
  const [params, setParams] = useSearchParams()
  const list = useQuery({ queryKey: qk.sources(projectId), queryFn: () => sourceApi.list(projectId) })
  const sources = useMemo(() => list.data?.sources ?? [], [list.data])
  const anyDiarized = sources.some((s) => s.diarization_status === 'done')
  const speakersQ = useQuery({
    queryKey: qk.speakers(projectId),
    queryFn: () => speakerApi.overview(projectId),
    enabled: anyDiarized,
  })
  const speakers = useMemo(() => {
    const m = new Map<string, SpeakerLook>()
    for (const s of speakersQ.data?.speakers ?? []) m.set(s.id, { name: s.name, color: s.color })
    return m
  }, [speakersQ.data])
  const diarizeJob = useJobsOfKind(projectId, 'diarize')

  const selected = sources.find((s) => s.id === params.get('quelle')) ?? sources[0]
  const chapterParam = params.get('kapitel')
  const chapter = chapterParam != null ? Number(chapterParam) : null
  const focusId = params.get('abschnitt')

  const update = (patch: Record<string, string | null>) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        for (const [k, v] of Object.entries(patch)) {
          if (v == null) next.delete(k)
          else next.set(k, v)
        }
        return next
      },
      { replace: true },
    )
  }

  const diarize = useMutation({
    mutationFn: () => speakerApi.diarize(projectId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      navigate(stepPath(projectId, 3))
    },
  })

  const withTranscript = sources.filter((s) => ['ready', 'approved'].includes(s.transcript_status))
  const approvedCount = sources.filter((s) => s.transcript_status === 'approved').length
  const allDiarized = sources.length > 0 && sources.every((s) => s.diarization_status === 'done')
  const diarizing = isActive(diarizeJob.active)

  const primary = allDiarized ? (
    <Button variant="primary" size="lg" iconRight={<ArrowRight className="size-4" aria-hidden />} onClick={() => navigate(stepPath(projectId, 3))}>
      Weiter zu den Sprechern
    </Button>
  ) : (
    <div className="flex flex-wrap gap-2 sm:justify-end">
      <Button size="lg" disabled={!withTranscript.length} onClick={() => navigate(`${stepPath(projectId, 3)}?ansicht=zeitleiste`)}>
        Sprecher manuell zuordnen
      </Button>
      <Button
        variant="primary"
        size="lg"
        disabled={!withTranscript.length || diarizing}
        loading={diarize.isPending || diarizing}
        onClick={() => diarize.mutate()}
        iconRight={<ArrowRight className="size-4" aria-hidden />}
      >
        {diarizing ? 'Sprecher werden erkannt …' : 'Sprecher erkennen'}
      </Button>
    </div>
  )

  return (
    <div className="space-y-6">
      <StepHeader n={2} info={step} projectId={projectId} actions={primary}>
        Prüfe und korrigiere die automatische Transkription. Klicke auf ein Wort oder eine Zeitmarke, um dorthin zu springen.
        Unsicher erkannte Wörter sind unterstrichen. Freigegebene Transkripte sind die Grundlage für Serienbibel und Skript.
      </StepHeader>
      {diarize.error ? <ErrorBox error={diarize.error} onRetry={() => diarize.mutate()} /> : null}
      {diarizeJob.active ? <InlineJob job={diarizeJob.active} /> : null}
      {sources.length && approvedCount < sources.length && withTranscript.length ? (
        <p className="text-sm text-muted" data-testid="approval-summary">
          {approvedCount} von {plural(sources.length, 'Transkript', 'Transkripten')} freigegeben. Sprecher kannst du schon
          vor der Freigabe zuordnen oder erkennen lassen.
        </p>
      ) : null}

      <TranscriptSearch
        projectId={projectId}
        onOpen={(seg) => {
          const src = sources.find((s) => s.id === seg.source_id)
          update({ quelle: seg.source_id, kapitel: src && src.chapters.length > 1 ? String(seg.chapter_idx) : null, abschnitt: seg.id })
          if (src) player.playAt(sourceTrack(src), seg.start, seg.end)
        }}
      />

      {list.isPending ? <Spinner label="Quellen werden geladen …" /> : null}
      {list.error ? <ErrorBox error={list.error} onRetry={() => void list.refetch()} /> : null}
      {list.data && !sources.length ? (
        <EmptyState title="Keine Quellen" action={<Button onClick={() => navigate(stepPath(projectId, 1))}>Zu den Quellen</Button>}>
          Lade zuerst in Schritt 1 Hörbücher hoch.
        </EmptyState>
      ) : null}

      {sources.length ? (
        <div className="space-y-4">
          <div role="tablist" aria-label="Quelle wählen" className="hw-scroll flex gap-2 overflow-x-auto pb-1">
            {sources.map((s) => {
              const active = s.id === selected?.id
              return (
                <button
                  key={s.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => update({ quelle: s.id, kapitel: null, abschnitt: null })}
                  className={cn(
                    'flex shrink-0 items-center gap-2 rounded-xl border px-3 py-2 text-left text-sm transition-colors',
                    active ? 'border-accent bg-accent-soft' : 'border-line bg-surface-1 hover:border-line-strong',
                  )}
                  data-testid="transcript-source-tab"
                >
                  <span className="max-w-[16rem] truncate font-medium">{s.display_name}</span>
                  {transcriptBadge(s)}
                </button>
              )
            })}
          </div>
          {selected ? (
            <SourceTranscript
              key={selected.id}
              projectId={projectId}
              source={selected}
              chapter={chapter}
              setChapter={(c) => update({ kapitel: c == null ? null : String(c), abschnitt: null })}
              focusId={focusId}
              setFocus={(id) => update({ abschnitt: id })}
              speakers={speakers}
            />
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
