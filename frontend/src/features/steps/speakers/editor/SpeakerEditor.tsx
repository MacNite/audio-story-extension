import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, ChevronLeft, ChevronRight, Maximize2, Minus, Pause, Play, Plus, Repeat, Undo2 } from 'lucide-react'
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { errorCode } from '../../../../api/client'
import { speakerApi } from '../../../../api/endpoints'
import { qk } from '../../../../api/keys'
import type { AssignPart, EditorOverview, EditorSource, Source, SpeakerOverview, SpeakerTimelineData, TimedWord, TimelineSegment } from '../../../../api/types'
import { usePlayer } from '../../../../components/player/PlayerContext'
import { Button, IconButton } from '../../../../components/ui/Button'
import { EmptyState } from '../../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../../components/ui/ErrorBox'
import { Checkbox, Input, Segmented, Select } from '../../../../components/ui/Field'
import { ProgressBar } from '../../../../components/ui/ProgressBar'
import { Spinner } from '../../../../components/ui/Spinner'
import { formatNumber, parseClock, plural } from '../../../../lib/format'
import { voiceTrack } from '../../common'
import { SpeakerTimeline } from '../SpeakerTimeline'
import { useSpeakerActions } from '../useSpeakerActions'
import type { Built } from './assignForm'
import {
  applyResult,
  between,
  buildCast,
  cutSegments,
  FILTERS,
  findFrom,
  formatTimecode,
  isOpen,
  isTarget,
  maxZoom,
  playRangesOf,
  quickChoices,
  resolveSegments,
  resolveWords,
  type EditorFilter,
  type Resolved,
  type Snap,
} from './editorLogic'
import { Inspector, type Selection } from './Inspector'
import { ModeControls } from './ModeControls'
import { SegmentList } from './SegmentList'
import { Tracks, type PickKind, type TimelineApi } from './Tracks'
import { usePlayheadFrame } from './usePlayheadFrame'

const BLOCKED: Record<NonNullable<EditorSource['blocked']>, string> = {
  rights: 'Rechte nicht bestätigt',
  unused: 'nicht zur Nutzung ausgewählt',
  transcript: 'kein Transkript',
}

function Timecode({ trackIds }: { trackIds: string[] }) {
  const ref = useRef<HTMLSpanElement>(null)
  usePlayheadFrame(trackIds, (t) => {
    if (ref.current) ref.current.textContent = formatTimecode(t ?? 0)
  })
  return <span ref={ref} className="min-w-28 text-sm font-semibold tabular-nums" data-testid="editor-time" />
}

interface Props {
  projectId: string
  sources: Source[]
  overview: SpeakerOverview
  info: EditorOverview
  /** Gewünschte Folge und Stelle (Sekunden) */
  sourceId: string | null
  focusAt: number | null
  onSourceChange: (id: string, at?: number) => void
  onCompare: (a: string, b: string) => void
}

/** Manueller Editor: Folge wählen, hören, markieren, zuordnen – auch ganz ohne automatische Erkennung. */
export function SpeakerEditor(props: Props) {
  const { projectId, sources, overview, info, sourceId, onSourceChange } = props
  const [lanes, setLanes] = useState(false)
  const [prefs, setPrefs] = useState<Prefs>({ snap: 'segment', filter: 'all', follow: true, autoplay: false })
  const usable = info.sources.filter((s) => !s.blocked)
  const current = usable.find((s) => s.id === sourceId) ?? usable[0]
  const source = sources.find((s) => s.id === current?.id)
  const fresh = !overview.speakers.length && !overview.roles.length

  if (!info.sources.length)
    return <EmptyState title="Noch keine Folge">Lade in Schritt 1 eine Audiodatei hoch und transkribiere sie in Schritt 2.</EmptyState>
  if (!current || !source)
    return (
      <EmptyState title="Noch keine Folge zum Zuordnen">
        <ul className="space-y-1 text-left" data-testid="blocked-sources">
          {info.sources.map((s) => (
            <li key={s.id}>
              <strong>{s.name}</strong>: {s.blocked ? BLOCKED[s.blocked] : 'wird geladen'}
            </li>
          ))}
        </ul>
        <p className="mt-3">Rechte und Nutzung stellst du in Schritt 1 ein, das Transkript entsteht in Schritt 2.</p>
      </EmptyState>
    )
  const at = usable.findIndex((s) => s.id === current.id)
  const step = (d: 1 | -1) => usable[at + d] && onSourceChange(usable[at + d].id)
  return (
    <div className="space-y-4" data-testid="speaker-editor">
      {fresh && !info.mode_chosen ? <ModeControls projectId={projectId} info={info} fresh onJump={onSourceChange} /> : null}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="flex min-w-0 items-center gap-1">
          <IconButton size="sm" label="Vorherige Folge" disabled={at <= 0} onClick={() => step(-1)}>
            <ChevronLeft className="size-4" aria-hidden />
          </IconButton>
          <Select aria-label="Folge" className="w-auto max-w-[60vw] min-w-0 py-1.5 sm:max-w-md" value={current.id} onChange={(e) => onSourceChange(e.target.value)} data-testid="editor-source">
            {info.sources.map((s) => (
              <option key={s.id} value={s.id} disabled={!!s.blocked}>
                {s.name}
                {s.blocked ? ` (${BLOCKED[s.blocked]})` : ''}
              </option>
            ))}
          </Select>
          <IconButton size="sm" label="Nächste Folge" disabled={at >= usable.length - 1} onClick={() => step(1)}>
            <ChevronRight className="size-4" aria-hidden />
          </IconButton>
        </div>
        {fresh && !info.mode_chosen ? null : <ModeControls projectId={projectId} info={info} fresh={false} onJump={onSourceChange} />}
        {overview.speakers.length ? (
          <Checkbox checked={lanes} onCheckedChange={setLanes} label="Spur je Sprecher (Vergleich)" testId="lane-view" />
        ) : null}
      </div>
      {lanes && overview.speakers.length ? (
        <SpeakerTimeline
          projectId={projectId}
          sources={[source]}
          speakers={overview.speakers}
          sourceId={source.id}
          focusAt={props.focusAt}
          onSourceChange={onSourceChange}
          onCompare={props.onCompare}
        />
      ) : (
        <SourceEditor key={source.id} {...props} source={source} current={current} next={usable.slice(at + 1)} prefs={prefs} onPrefs={(p) => setPrefs((x) => ({ ...x, ...p }))} />
      )}
    </div>
  )
}

interface Prefs {
  snap: Snap
  filter: EditorFilter
  follow: boolean
  autoplay: boolean
}

function SourceEditor({
  projectId,
  overview,
  info,
  source,
  current,
  next,
  focusAt,
  prefs,
  onPrefs,
  onSourceChange,
}: Props & { source: Source; current: EditorSource; next: EditorSource[]; prefs: Prefs; onPrefs: (p: Partial<Prefs>) => void }) {
  const qc = useQueryClient()
  const player = usePlayer()
  const idBase = useId()
  const { undo, refreshAll, fail } = useSpeakerActions(projectId)
  const timeline = useRef<TimelineApi>(null)
  const q = useQuery({ queryKey: qk.editorTimeline(projectId, source.id), queryFn: () => speakerApi.timelineDetail(source.id) })
  const data = q.data
  const segments = useMemo(() => data?.segments ?? [], [data])
  const { speakers, roles } = overview
  const { mode } = info
  const cast = useMemo(() => buildCast(speakers, roles), [speakers, roles])
  const { snap, filter, follow } = prefs

  /* --- Auswahl --- */
  const [active, setActive] = useState<string | null>(null)
  const [marks, setMarks] = useState<Set<string>>(new Set())
  const [range, setRange] = useState<Resolved | null>(null)
  const [marking, setMarking] = useState(false)
  const [touchMark, setTouchMark] = useState(false)
  /** Von wo aus Pfeiltasten weitergehen und Umschalt-Bereiche beginnen */
  const cursor = useRef<string | null>(null)
  const anchor = useRef<string | null>(null)
  const [ended, setEnded] = useState(false)
  const [saved, setSaved] = useState(0)
  const [zoomPick, setZoom] = useState<number | null>(null)
  const [query, setQuery] = useState('')
  const [markIn, setMarkIn] = useState<number | null>(null)
  const [loop, setLoop] = useState(false)

  const duration = Math.max(data?.duration ?? source.duration_s ?? 0, segments.at(-1)?.end ?? 0, 1)
  // Anfangs etwa eineinhalb Minuten zeigen (Telefon: eine halbe) – Text lesbar, Umgebung sichtbar
  const zoom = zoomPick ?? 2 ** Math.max(0, Math.ceil(Math.log2(duration / (window.innerWidth < 640 ? 30 : 90))))

  const dialogue = overview.sources.some((s) => s.id === source.id && s.dialogue_track)
  const [useDialogue, setUseDialogue] = useState(false)
  const track = useMemo(() => voiceTrack(source, dialogue && useDialogue), [source, dialogue, useDialogue])
  const trackIds = useMemo(() => [track.id], [track])
  const mine = player.isCurrent(track.id)
  const position = () => (mine ? (player.audio?.currentTime ?? 0) : null)

  // Beim Verlassen oder Folgenwechsel endet eine laufende Bereichswiedergabe (auch die Wiederholung)
  const stop = useRef<() => void>(() => {})
  useEffect(() => {
    stop.current = () => {
      if (player.track && [`source:${source.id}`, `dialogue:${source.id}`].includes(player.track.id)) player.stopRanges()
    }
  })
  useEffect(() => () => stop.current(), [])

  const selection = useMemo((): Selection | null => {
    if (range) {
      const ids = new Set([...range.segmentIds, ...range.parts.map((p) => p.segment_id), ...range.pending.map((p) => p.id)])
      const segs = segments.filter((s) => ids.has(s.id))
      return {
        segments: segs,
        parts: range.parts,
        pending: range.pending,
        start: range.start,
        end: range.end,
        seconds: range.end - range.start,
        contiguous: true,
        marked: false,
        textless: !segs.length,
      }
    }
    const ids = marks.size ? marks : new Set(active ? [active] : [])
    const segs = segments.filter((s) => ids.has(s.id))
    if (!segs.length) return null
    const spans = playRangesOf(segments, ids)
    return {
      segments: segs,
      parts: [],
      pending: [],
      start: spans[0][0],
      end: spans[spans.length - 1][1],
      seconds: segs.reduce((n, s) => n + s.end - s.start, 0),
      contiguous: spans.length === 1,
      marked: marks.size > 0,
      textless: false,
    }
  }, [range, marks, active, segments])
  const selected = useMemo(() => new Set(selection?.segments.map((s) => s.id)), [selection])

  /** Neue Auswahl: Hinweise und Fehler zur vorigen gehören nicht mehr dazu. */
  const fresh = () => {
    setEnded(false)
    if (assign.isError) assign.reset()
  }
  const clear = () => {
    fresh()
    setActive(null)
    setMarks(new Set())
    setRange(null)
    setMarkIn(null)
  }
  const choose = (id: string, reveal = true) => {
    setActive(id)
    setMarks(new Set())
    setRange(null)
    fresh()
    cursor.current = anchor.current = id
    const s = segments.find((x) => x.id === id)
    if (s && reveal) timeline.current?.reveal(s.start, s.end)
  }
  const toggle = (id: string) => {
    const n = new Set(marks)
    // Mit Strg/⌘ erweitern: Der zuvor angeklickte Abschnitt gehört dazu
    if (!marks.size && active && active !== id) n.add(active)
    if (!n.delete(id)) n.add(id)
    setMarks(n)
    setRange(null)
    setActive(n.size ? id : null)
    cursor.current = anchor.current = id
  }
  const extend = (id: string) => {
    setMarks(new Set(between(segments, anchor.current, id)))
    setRange(null)
    setActive(id)
    cursor.current = id
  }
  const pick = (id: string, kind: PickKind) => {
    fresh()
    if (kind === 'range') extend(id)
    else if (kind === 'toggle' || marking) toggle(id)
    else choose(id, false)
  }

  const loadWords = async (list: TimelineSegment[]) => {
    const out: Record<string, TimedWord[]> = {}
    await Promise.all(
      list
        .filter((s) => s.word_times)
        .map(async (s) => {
          const r = await qc.fetchQuery({
            queryKey: qk.editorWords(projectId, source.id, data?.revision ?? '', s.start, s.end),
            queryFn: () => speakerApi.words(source.id, s.start, s.end),
            staleTime: 60_000,
          })
          if (r.words[s.id]) out[s.id] = r.words[s.id]
        }),
    )
    return out
  }
  const applyRange = async (a: number, b: number) => {
    const from = Math.max(0, Math.min(a, b))
    const to = Math.min(duration, Math.max(a, b))
    if (to - from < 0.01) return
    let res: Resolved
    if (snap === 'segment') res = resolveSegments(segments, from, to)
    else {
      let words: Record<string, TimedWord[]>
      try {
        words = await loadWords(cutSegments(segments, from, to))
      } catch (e) {
        fail(e)
        return
      }
      res = resolveWords(segments, from, to, words)
    }
    setMarks(new Set())
    setActive(null)
    setRange(res)
    setMarkIn(null)
    fresh()
  }
  const addPart = async (p: AssignPart) => {
    const s = segments.find((x) => x.id === p.segment_id)
    if (!s) return
    const whole = p.from_char == null && p.to_char == null
    let [a, b] = [p.from_time ?? s.start, p.to_time ?? s.end]
    if (!whole && s.word_times) {
      try {
        const w = (await loadWords([s]))[s.id] ?? []
        if (p.from_char != null) a = w.find((x) => x[3] >= p.from_char!)?.[1] ?? a
        if (p.to_char != null) b = w.findLast((x) => x[4] <= p.to_char!)?.[2] ?? b
      } catch (e) {
        fail(e)
        return
      }
    }
    const base: Resolved = range ?? { start: s.start, end: s.end, segmentIds: [], parts: [], pending: [] }
    const single = base.segmentIds.length + base.parts.length + base.pending.length <= 1
    setRange({
      ...base,
      start: single ? a : base.start,
      end: single ? b : base.end,
      segmentIds: whole ? [...base.segmentIds, s.id] : base.segmentIds,
      parts: whole ? base.parts : [...base.parts, p],
      pending: base.pending.filter((x) => x.id !== s.id),
    })
    setActive(null)
    setMarks(new Set())
  }

  /* --- Wiedergabe --- */
  const playSelection = () => {
    if (!selection) return
    const spans: [number, number][] = selection.contiguous ? [[selection.start, selection.end]] : playRangesOf(segments, selected)
    player.playRanges(track, spans, loop)
  }
  const playOne = (id: string) => {
    const s = segments.find((x) => x.id === id)
    if (s) player.playRanges(track, [[s.start, s.end]], loop)
  }
  const seek = (t: number) => {
    if (mine) player.seek(t)
    else player.load(track, { startAt: t, autoplay: false })
  }
  const jump = (t: number) => {
    seek(t)
    timeline.current?.reveal(t, t, true)
  }

  /* --- Navigation --- */
  const go = (dir: 1 | -1, from: string | null = cursor.current, list = segments) => {
    const at = list.findIndex((s) => s.id === from)
    const start = at >= 0 ? at : dir > 0 ? -1 : list.length
    const i = findFrom(list, start, dir, (s) => isTarget(s, filter, cast))
    if (i < 0) {
      if (dir > 0) setEnded(true)
      return null
    }
    const s = list[i]
    setActive(s.id)
    setMarks(new Set())
    setRange(null)
    setEnded(false)
    cursor.current = anchor.current = s.id
    timeline.current?.reveal(s.start, s.end)
    return s
  }
  const firstOpen = segments.find((s) => isTarget(s, filter, cast))
  const nextSource = next.find((s) => s.progress.done < s.progress.total) ?? next[0]

  // Einmal zur gewünschten Stelle springen, sobald die Daten da sind
  const jumped = useRef<number | null>(null)
  useEffect(() => {
    if (!data || focusAt == null || jumped.current === focusAt) return
    jumped.current = focusAt
    const s = data.segments.find((x) => x.end > focusAt)
    const id = requestAnimationFrame(() => {
      if (s) {
        setActive(s.id)
        cursor.current = anchor.current = s.id
      }
      timeline.current?.reveal(focusAt, s?.end ?? focusAt, true)
    })
    return () => cancelAnimationFrame(id)
  }, [data, focusAt])

  const words = query.trim().toLocaleLowerCase('de')
  const hitList = useMemo(() => (words.length > 1 ? segments.filter((s) => s.text.toLocaleLowerCase('de').includes(words)) : []), [segments, words])
  const hits = useMemo(() => (words.length > 1 ? new Set(hitList.map((s) => s.id)) : null), [hitList, words])
  const goHit = (dir: 1 | -1) => {
    if (!hits?.size) return
    const at = segments.findIndex((s) => s.id === cursor.current)
    let i = findFrom(segments, at >= 0 ? at : dir > 0 ? -1 : segments.length, dir, (s) => hits.has(s.id))
    if (i < 0) i = findFrom(segments, dir > 0 ? -1 : segments.length, dir, (s) => hits.has(s.id))
    if (i >= 0) choose(segments[i].id)
  }

  /* --- Speichern --- */
  const assign = useMutation({
    mutationFn: ({ built, sel }: { built: Pick<Built, 'speaker' | 'role' | 'link'>; next: boolean; sel: Selection }) => {
      const cut = new Set(sel.parts.map((p) => p.segment_id))
      return speakerApi.assign(projectId, {
        source_id: source.id,
        expected_revision: data?.revision ?? '',
        segment_ids: sel.segments.filter((s) => !cut.has(s.id)).map((s) => s.id),
        parts: sel.parts,
        speaker: built.speaker,
        role: built.role,
        link_speaker_to_role: built.link,
      })
    },
    onSuccess: async (r, { next: forward }) => {
      const key = qk.editorTimeline(projectId, source.id)
      // Eine noch laufende ältere Abfrage darf den neuen Stand nicht überschreiben
      await qc.cancelQueries({ queryKey: key })
      const updated = data ? applyResult(data, r) : undefined
      if (updated) qc.setQueryData<SpeakerTimelineData>(key, updated)
      setSaved((n) => n + 1)
      setRange(null)
      const last = r.segment_ids.at(-1) ?? null
      cursor.current = anchor.current = last
      let target = null
      // Neue Sprecher/Rollen kennt `cast` erst nach dem Auffrischen – gesucht wird nur hinter der Stelle
      if (forward && updated) target = go(1, last, updated.segments)
      if (!target) {
        setActive(r.segment_ids.length === 1 ? last : null)
        setMarks(new Set(r.segment_ids.length > 1 ? r.segment_ids : []))
      } else if (prefs.autoplay) player.playRanges(track, [[target.start, target.end]], loop)
      timeline.current?.focus()
      void refreshAll(updated ? key : undefined)
    },
    onError: (e) => {
      // Auswahl bleibt; bei veraltetem Stand holt die Ansicht den aktuellen
      if (errorCode(e) !== 'link_required') void refreshAll()
    },
  })
  const doUndo = () => {
    const last = info.undo
    if (!last || undo.isPending) return
    undo.mutate(last.id)
    setRange(null)
    setEnded(false)
  }

  const quick = useMemo(() => quickChoices(speakers, cast, mode), [speakers, cast, mode])
  const locked = current.busy
    ? `${current.busy.label}: Für diese Folge ${current.busy.status === 'paused' ? 'ist ein Auftrag pausiert' : 'läuft ein Auftrag'}. Anhören geht weiter, Änderungen sind bis zum Abschluss gesperrt.`
    : null
  const writable = !!selection && !selection.textless && !selection.pending.length && !locked && !assign.isPending

  const onListKey = (e: KeyboardEvent<HTMLElement>) => {
    if (!segments.length || e.ctrlKey || e.metaKey || e.altKey) return
    const at = segments.findIndex((s) => s.id === cursor.current)
    const step = (i: number) => {
      e.preventDefault()
      const s = segments[Math.max(0, Math.min(segments.length - 1, i))]
      if (e.shiftKey) extend(s.id)
      else {
        // Bestehende Markierungen bleiben beim Weitergehen erhalten (Leertaste markiert weitere)
        setActive(s.id)
        setRange(null)
        cursor.current = s.id
        if (!marks.size) anchor.current = s.id
      }
      fresh()
      timeline.current?.reveal(s.start, s.end)
    }
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') step(at + 1)
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') step(at < 0 ? 0 : at - 1)
    else if (e.key === 'Home') step(0)
    else if (e.key === 'End') step(segments.length - 1)
    else if (e.key === 'Enter') {
      e.preventDefault()
      playSelection()
    } else if (e.key === ' ' && active) {
      e.preventDefault()
      const n = new Set(marks)
      if (!n.delete(active)) n.add(active)
      setMarks(n)
      anchor.current = active
    }
  }
  /** Gilt nur innerhalb des Editors und nie, während jemand tippt. */
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    const el = e.target as HTMLElement
    if (e.defaultPrevented || el.closest('input, textarea, select, [contenteditable], [role="dialog"]')) return
    if (e.key === 'Escape' && (selection || markIn != null)) {
      e.preventDefault()
      clear()
    } else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z') {
      e.preventDefault()
      if (!locked) doUndo()
    } else if (/^[1-9]$/.test(e.key) && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const c = quick[Number(e.key) - 1]
      if (!c || !writable || !selection) return
      e.preventDefault()
      assign.mutate({ built: { speaker: c.speaker, role: mode === 'one_to_one' ? { action: 'keep' } : c.role, link: false }, next: true, sel: selection })
    }
  }

  const p = current.progress
  const openHere = segments.length ? segments.filter((s) => isOpen(s, cast)).length : p.total - p.done
  const max = maxZoom(duration, 800)
  const [timeText, setTimeText] = useState('')

  return (
    <section aria-label="Manueller Editor" className="space-y-3" data-testid="speaker-timeline" onKeyDown={onKey}>
      <div className="space-y-1" data-testid="editor-progress">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 text-sm">
          <span>
            <strong>
              {formatNumber(p.done)} von {plural(p.total, 'Abschnitt', 'Abschnitten')}
            </strong>{' '}
            mit Sprecher und Rolle
          </span>
          <span className="text-xs text-muted">
            ohne Sprecher {formatNumber(p.no_speaker)} · ohne Rolle {formatNumber(p.no_role)} · von Hand {formatNumber(p.manual)} · automatisch{' '}
            {formatNumber(p.automatic)}
          </span>
        </div>
        <ProgressBar value={p.total ? (100 * p.done) / p.total : 0} label="Zugeordnete Abschnitte" />
      </div>
      {locked ? (
        <Notice tone="warning" testId="editor-locked">
          {locked}
        </Notice>
      ) : null}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-2" role="group" aria-label="Wiedergabe">
        <div className="flex items-center gap-1">
          <Button size="sm" icon={<ChevronLeft className="size-4" aria-hidden />} onClick={() => go(-1)} title="Vorherige offene Stelle" aria-label="Vorherige offene Stelle">
            <span className="hidden sm:inline">Offene</span>
          </Button>
          <IconButton size="sm" variant="secondary" label={mine && player.playing ? 'Pause' : 'Wiedergabe'} onClick={() => (mine ? player.toggle() : player.load(track))} data-testid="editor-play">
            {mine && player.playing ? <Pause className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
          </IconButton>
          <IconButton
            size="sm"
            variant={loop ? 'primary' : 'secondary'}
            label="Auswahl wiederholen"
            aria-pressed={loop}
            onClick={() => {
              setLoop(!loop)
              if (mine) player.setLoop(!loop)
            }}
            data-testid="editor-loop"
          >
            <Repeat className="size-4" aria-hidden />
          </IconButton>
          <Button size="sm" iconRight={<ChevronRight className="size-4" aria-hidden />} onClick={() => go(1)} data-testid="next-open">
            Nächste offene Stelle
          </Button>
        </div>
        <Timecode trackIds={trackIds} />
        <div className="flex items-center gap-1">
          <IconButton size="sm" label="Verkleinern" disabled={zoom <= 1} onClick={() => timeline.current?.zoomBy(-1)}>
            <Minus className="size-4" aria-hidden />
          </IconButton>
          <span className="w-12 text-center text-xs text-muted tabular-nums" data-testid="editor-zoom">
            {formatNumber(zoom, zoom < 10 ? 1 : 0)}×
          </span>
          <IconButton size="sm" label="Vergrößern" disabled={zoom >= max * 2} onClick={() => timeline.current?.zoomBy(1)}>
            <Plus className="size-4" aria-hidden />
          </IconButton>
          <Button size="sm" variant="ghost" icon={<Maximize2 className="size-3.5" aria-hidden />} onClick={() => timeline.current?.fit()}>
            Einpassen
          </Button>
        </div>
        <Checkbox checked={follow} onCheckedChange={(v) => onPrefs({ follow: v })} label="Position folgen" testId="follow" />
        {source.chapters.length > 1 ? (
          <Select aria-label="Zu Kapitel springen" className="w-auto max-w-48 py-1.5" value="" onChange={(e) => e.target.value && jump(Number(e.target.value))}>
            <option value="">Kapitel …</option>
            {source.chapters.map((c, i) => (
              <option key={i} value={c.start}>
                {c.title}
              </option>
            ))}
          </Select>
        ) : null}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            const t = parseClock(timeText)
            if (t != null) jump(Math.min(t, duration))
          }}
        >
          <Input
            aria-label="Zu Zeit springen"
            aria-invalid={(timeText !== '' && parseClock(timeText) == null) || undefined}
            placeholder="Zeit, z. B. 1:23,5"
            value={timeText}
            onChange={(e) => setTimeText(e.target.value)}
            className="w-36 py-1.5"
          />
        </form>
        {dialogue ? (
          <Select aria-label="Was abgespielt wird" className="w-auto py-1.5" value={useDialogue ? 'd' : 'o'} onChange={(e) => setUseDialogue(e.target.value === 'd')}>
            <option value="o">Original</option>
            <option value="d">Dialogspur</option>
          </Select>
        ) : null}
        <div className="ml-auto flex items-center gap-2">
          <span className="text-xs text-muted" role="status" data-testid="editor-saved">
            {assign.isPending ? 'Speichert …' : assign.error ? 'Nicht gespeichert' : saved ? 'Gespeichert' : ''}
          </span>
          <Button
            size="sm"
            icon={<Undo2 className="size-3.5" aria-hidden />}
            disabled={!info.undo || !!locked}
            loading={undo.isPending}
            onClick={doUndo}
            title={info.undo ? `Rückgängig: ${info.undo.label} (Strg+Z)` : 'Nichts zum Rückgängigmachen'}
            data-testid="editor-undo"
          >
            Rückgängig
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Segmented<Snap>
          size="sm"
          label="Einrasten an"
          value={snap}
          onChange={(v) => onPrefs({ snap: v })}
          options={[
            { value: 'segment', label: 'Abschnitte' },
            { value: 'word', label: 'Wörter' },
          ]}
        />
        <Checkbox checked={marking} onCheckedChange={setMarking} label="Mehrere markieren" testId="timeline-mark" />
        <Checkbox checked={touchMark} onCheckedChange={setTouchMark} label="Mit dem Finger Bereich ziehen" testId="touch-range" className="pointer-fine:hidden" />
        <div className="flex items-center gap-1">
          <Button size="sm" variant={markIn != null ? 'primary' : 'ghost'} disabled={!mine} onClick={() => setMarkIn(position())} title="Bereichsanfang auf die Abspielposition setzen" data-testid="mark-in">
            Anfang hier
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={!mine || markIn == null}
            onClick={() => {
              const t = position()
              if (t != null && markIn != null) void applyRange(markIn, t)
            }}
            title="Bereichsende auf die Abspielposition setzen"
            data-testid="mark-out"
          >
            Ende hier
          </Button>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted">Zeigen</span>
          <Select className="w-auto py-1.5" value={filter} onChange={(e) => onPrefs({ filter: e.target.value as EditorFilter })} data-testid="editor-filter">
            {FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </Select>
        </label>
        <form
          role="search"
          className="flex items-center gap-1"
          onSubmit={(e) => {
            e.preventDefault()
            goHit(1)
          }}
        >
          <Input aria-label="Text in dieser Folge suchen" placeholder="Text suchen" value={query} onChange={(e) => setQuery(e.target.value)} className="w-40 py-1.5" data-testid="editor-search" />
          {hits ? (
            <>
              <span className="text-xs text-muted" aria-live="polite">
                {plural(hits.size, 'Treffer', 'Treffer')}
              </span>
              <IconButton size="sm" label="Vorheriger Treffer" disabled={!hits.size} onClick={() => goHit(-1)}>
                <ChevronLeft className="size-4" aria-hidden />
              </IconButton>
              <IconButton size="sm" label="Nächster Treffer" type="submit" disabled={!hits.size}>
                <ChevronRight className="size-4" aria-hidden />
              </IconButton>
            </>
          ) : null}
        </form>
      </div>

      {q.isPending ? <Spinner label="Folge wird geladen …" /> : null}
      {q.error ? <ErrorBox error={q.error} onRetry={() => void q.refetch()} /> : null}
      {mine && player.error ? <ErrorBox message={player.error} hint="Zuordnen kannst du trotzdem weiter." onRetry={() => player.load(track)} compact /> : null}
      {data && !segments.length ? <EmptyState title="Kein Text in dieser Folge">Das Transkript enthält keine Abschnitte.</EmptyState> : null}
      {data && segments.length ? (
        <>
          <Tracks
            ref={timeline}
            projectId={projectId}
            source={source}
            trackIds={trackIds}
            segments={segments}
            revision={data.revision ?? ''}
            cast={cast}
            mode={mode}
            filter={filter}
            selected={selected}
            active={active}
            hits={hits}
            range={range ? [range.start, range.end] : null}
            duration={duration}
            zoom={zoom}
            follow={follow}
            touchMark={touchMark}
            idBase={idBase}
            onZoom={setZoom}
            onFollow={(v) => onPrefs({ follow: v })}
            onSeek={seek}
            onPick={pick}
            onPlay={playOne}
            onRange={(a, b) => void applyRange(a, b)}
            onKeyDown={onListKey}
          />
          {ended ? (
            <Notice
              tone={openHere ? 'info' : 'success'}
              testId="editor-ended"
              action={
                <span className="flex flex-wrap gap-2">
                  {firstOpen ? (
                    <Button size="sm" onClick={() => choose(firstOpen.id)}>
                      Von vorn suchen
                    </Button>
                  ) : null}
                  {nextSource ? (
                    <Button size="sm" variant="primary" iconRight={<ArrowRight className="size-3.5" aria-hidden />} onClick={() => onSourceChange(nextSource.id)} data-testid="next-source">
                      Zur Folge „{nextSource.name}“
                    </Button>
                  ) : null}
                </span>
              }
            >
              {openHere
                ? 'Bis zum Ende dieser Folge gibt es keine weitere passende Stelle.'
                : 'Diese Folge ist vollständig zugeordnet.'}
            </Notice>
          ) : null}
          <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-4 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
            <div className="space-y-2">
              <Inspector
                selection={selection}
                speakers={speakers}
                roles={roles}
                cast={cast}
                mode={mode}
                quick={quick}
                locked={locked}
                busy={assign.isPending}
                error={assign.error}
                saved={saved}
                position={position}
                onRange={(a, b) => void applyRange(a, b)}
                onPart={(x) => void addPart(x)}
                onPlay={playSelection}
                onApply={(built, forward) => selection && assign.mutate({ built, next: forward, sel: selection })}
                onClear={clear}
              />
              <Checkbox checked={prefs.autoplay} onCheckedChange={(v) => onPrefs({ autoplay: v })} label="Nach „weiter“ die nächste Stelle gleich abspielen" testId="autoplay-next" />
            </div>
            <div className="space-y-3">
              <details open className="rounded-xl border border-line bg-surface-1">
                <summary className="cursor-pointer px-4 py-2.5 text-sm font-medium">Abschnitte als Liste</summary>
                <div className="border-t border-line">
                  <SegmentList
                    segments={segments}
                    cast={cast}
                    filter={filter}
                    selected={selected}
                    active={active}
                    onPick={(id, kind) => {
                      pick(id, kind)
                      const s = segments.find((x) => x.id === id)
                      if (s) timeline.current?.reveal(s.start, s.end)
                    }}
                  />
                </div>
              </details>
              <details className="rounded-xl border border-line bg-surface-1 text-sm">
                <summary className="cursor-pointer px-4 py-2.5 font-medium">Bedienung und Zeichen</summary>
                <ul className="list-disc space-y-1 border-t border-line py-3 pr-4 pl-8 text-muted">
                  <li>Klick wählt, Doppelklick oder Eingabe spielt. Klick auf Audio oder Zeitlineal springt dorthin.</li>
                  <li>Ziehen über Audio oder Zuordnung markiert einen Bereich; die Griffe verschieben Anfang und Ende.</li>
                  <li>Umschalt wählt durchgehend, Strg/⌘ einzelne Abschnitte. Tastatur: Pfeile, Umschalt+Pfeile, Leertaste markiert, Esc hebt auf.</li>
                  <li>1–9 ordnet schnell zu, Strg/⌘+Z macht rückgängig, Strg/⌘+Mausrad zoomt.</li>
                  <li>Durchgezogener Rand = von Hand, gestrichelt = automatisch, „?“ = unsicher, gestreift = mehrere sprechen gleichzeitig.</li>
                </ul>
              </details>
            </div>
          </div>
        </>
      ) : null}
    </section>
  )
}
