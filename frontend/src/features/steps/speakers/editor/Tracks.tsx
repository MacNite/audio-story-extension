import { useQuery } from '@tanstack/react-query'
import {
  memo,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
  type Ref,
} from 'react'
import { sourceApi, speakerApi } from '../../../../api/endpoints'
import { qk } from '../../../../api/keys'
import type { Source, SpeakerMode, TimedWord, TimelineSegment } from '../../../../api/types'
import { usePlayer, usePlayerTime } from '../../../../components/player/PlayerContext'
import { useTheme } from '../../../../hooks/useTheme'
import { cn } from '../../../../lib/cn'
import { formatClock } from '../../../../lib/format'
import { findSegmentAt } from '../../common'
import { visibleRange } from '../speakerLogic'
import {
  anchoredScroll,
  type Cast,
  columnPeaks,
  type EditorFilter,
  formatTimecode,
  isOpen,
  matches,
  maxZoom,
  MIN_BLOCK,
  peakWindow,
  roleOf,
  speakerOf,
  statusText,
  thin,
  tickStep,
} from './editorLogic'
import { usePlayheadFrame } from './usePlayheadFrame'

export interface TimelineApi {
  zoomBy: (steps: number) => void
  fit: () => void
  /** Stelle sichtbar machen; bei `center` immer, sonst nur, wenn sie außerhalb liegt. */
  reveal: (from: number, to?: number, center?: boolean) => void
  focus: () => void
}

export type PickKind = 'single' | 'toggle' | 'range'

const RULER = 24
const AUDIO = 72
const TEXT = 60
const LANE = 34
/** Ab dieser Auflösung (Pixel je Sekunde) werden einzelne Wörter an ihrer Zeit gezeichnet. */
const WORD_PPS = 70
const WORD_CHUNK = 60
const STRIPES = 'repeating-linear-gradient(45deg, transparent 0 4px, rgb(0 0 0 / 0.28) 4px 7px)'

function Playhead({ trackIds, pps, onFrame }: { trackIds: string[]; pps: number; onFrame: (t: number) => void }) {
  const ref = useRef<HTMLDivElement>(null)
  usePlayheadFrame(trackIds, (t) => {
    const el = ref.current
    if (!el) return
    el.style.display = t == null ? 'none' : ''
    if (t == null) return
    el.style.transform = `translateX(${t * pps}px)`
    onFrame(t)
  })
  return <div ref={ref} aria-hidden data-testid="playhead" className="pointer-events-none absolute inset-y-0 left-0 z-20 w-0.5 bg-danger" />
}

/** Umrandet die Passage, die gerade erklingt. */
function CurrentPassage({ trackIds, segments, pps, top }: { trackIds: string[]; segments: TimelineSegment[]; pps: number; top: number }) {
  const player = usePlayer()
  const t = usePlayerTime()
  const i = trackIds.some((id) => player.isCurrent(id)) ? findSegmentAt(segments, t) : -1
  if (i < 0) return null
  const s = segments[i]
  return (
    <div
      aria-hidden
      data-testid="current-passage"
      className="pointer-events-none absolute z-10 rounded-md border-2 border-danger/70"
      style={{ left: s.start * pps, width: Math.max(3, (s.end - s.start) * pps), top: top + 2, height: TEXT - 4 }}
    />
  )
}

const Wave = memo(function Wave({ source, left, width, pps, duration }: { source: Source; left: number; width: number; pps: number; duration: number }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const { theme } = useTheme()
  const base = useQuery({
    queryKey: qk.peaks(source.id),
    queryFn: () => sourceApi.peaks(source.id),
    enabled: source.has_peaks,
    staleTime: Infinity,
    retry: 1,
  })
  const win = peakWindow(left / pps, (left + width) / pps, duration)
  const detail = useQuery({
    queryKey: qk.detailPeaks(source.id, win?.[0] ?? 0, win?.[1] ?? 0),
    queryFn: () => sourceApi.regionPeaks(source.id, win?.[0] ?? 0, win?.[1] ?? 0, 4000),
    enabled: !!win && source.has_peaks,
    staleTime: Infinity,
    gcTime: 60_000,
    retry: false,
  })
  const fine = win ? detail.data : undefined
  const peaks = useMemo(
    () => fine ?? (base.data ? { start: 0, end: base.data.duration, peaks: base.data.peaks } : null),
    [fine, base.data],
  )
  useEffect(() => {
    const el = ref.current
    const ctx = el?.getContext?.('2d')
    if (!el || !ctx) return
    const dpr = window.devicePixelRatio || 1
    el.width = width * dpr
    el.height = AUDIO * dpr
    ctx.scale(dpr, dpr)
    ctx.clearRect(0, 0, width, AUDIO)
    if (!peaks) return
    const cols = columnPeaks(peaks.peaks, peaks.start, peaks.end, left / pps, pps, Math.ceil(width))
    ctx.fillStyle = getComputedStyle(el).getPropertyValue('--hw-wave').trim() || '#888'
    for (let x = 0; x < cols.length; x++) {
      const h = Math.max(1, cols[x] * (AUDIO - 12))
      ctx.fillRect(x, (AUDIO - h) / 2, 1, h)
    }
  }, [peaks, left, width, pps, theme])
  return (
    <>
      <canvas ref={ref} aria-hidden className="pointer-events-none sticky left-0 block" style={{ width, height: AUDIO }} data-testid="editor-waveform" />
      {!source.has_peaks || base.error ? (
        <p className="pointer-events-none sticky left-0 -mt-12 w-fit px-3 text-xs text-muted">Keine Wellenform vorhanden – Anhören und Zuordnen funktionieren trotzdem.</p>
      ) : null}
    </>
  )
})

interface BlockProps {
  segments: TimelineSegment[]
  cast: Cast
  mode: SpeakerMode
  filter: EditorFilter
  selected: Set<string>
  active: string | null
  hits: Set<string> | null
  pps: number
  from: number
  to: number
  idBase: string
  words: Record<string, TimedWord[]>
}

const blockBox = (s: TimelineSegment, pps: number) => ({ left: s.start * pps, width: Math.max(MIN_BLOCK, (s.end - s.start) * pps - 1) })

/** Was im sichtbaren Ausschnitt gezeichnet wird. */
function shown(segments: TimelineSegment[], from: number, to: number, pps: number, selected: Set<string>, active: string | null, cast: Cast) {
  const [i, j] = visibleRange(segments, from, to)
  return thin(
    segments.slice(i, j),
    pps,
    // Bei sehr großen Auswahlen genügt die Hervorhebung je Spalte
    (s) => s.id === active || (selected.size < 200 && selected.has(s.id)),
    (s) => isOpen(s, cast),
  )
}

const TextBlocks = memo(function TextBlocks({ segments, cast, filter, selected, active, hits, pps, from, to, idBase, words }: BlockProps) {
  return shown(segments, from, to, pps, selected, active, cast).map((s) => {
    const box = blockBox(s, pps)
    const w = pps >= WORD_PPS ? words[s.id] : undefined
    return (
      <div
        key={s.id}
        id={`${idBase}-${s.id}`}
        role="option"
        aria-selected={selected.has(s.id)}
        aria-label={`${formatClock(s.start)}, ${statusText(s, cast)}: ${s.text}`}
        title={`${formatTimecode(s.start)} – ${formatTimecode(s.end)}\n${statusText(s, cast)}\n${s.text}`}
        data-testid="timeline-segment"
        data-segment-id={s.id}
        className={cn(
          'absolute top-1 cursor-pointer overflow-hidden rounded-md border bg-surface-2 text-xs leading-[1.15rem]',
          selected.has(s.id) ? 'z-[1] border-accent bg-accent-soft ring-2 ring-accent' : 'border-line-strong',
          hits?.has(s.id) && 'border-warning bg-warning-soft',
          active === s.id && 'outline-2 outline-offset-1 outline-focus',
          !matches(s, filter, cast) && 'opacity-30',
        )}
        style={{ ...box, height: TEXT - 8 }}
      >
        {w
          ? w.map(([text, a], k) => (
              <span key={k} className="absolute top-4 border-l border-line pl-0.5 whitespace-nowrap" style={{ left: (a - s.start) * pps }}>
                {text}
              </span>
            ))
          : box.width > 26 && <span className="line-clamp-3 px-1.5 py-0.5">{s.text}</span>}
      </div>
    )
  })
})

/** Eine Zuordnungsspur. `kind` bestimmt, was der Block zeigt; im 1:1-Modus steht beides in einem Block. */
const AssignBlocks = memo(function AssignBlocks({
  kind,
  segments,
  cast,
  filter,
  selected,
  pps,
  from,
  to,
}: Omit<BlockProps, 'mode' | 'active' | 'hits' | 'idBase' | 'words'> & { kind: 'both' | 'speaker' | 'role' }) {
  return shown(segments, from, to, pps, selected, null, cast).map((s) => {
    const box = blockBox(s, pps)
    const speaker = speakerOf(s, cast)
    const role = roleOf(s, cast)
    const who = kind === 'role' ? role : speaker
    const manual = kind === 'role' ? !!s.role_manual : s.manual
    let label = who?.name ?? (kind === 'role' ? 'Rolle offen' : 'Nicht zugeordnet')
    if (kind === 'both' && speaker) label = !role ? `${speaker.name} · Rolle offen` : role.name === speaker.name ? speaker.name : `${speaker.name} / ${role.name}`
    return (
      <div
        key={s.id}
        aria-hidden
        data-testid={`assignment-${kind}`}
        data-segment-id={s.id}
        data-state={who ? (manual ? 'manual' : 'auto') : 'open'}
        title={statusText(s, cast)}
        className={cn(
          'absolute top-1 flex cursor-pointer items-center gap-1 overflow-hidden rounded-[5px] border px-1 text-[0.7rem] font-medium whitespace-nowrap',
          who ? 'text-fg' : 'border-dashed border-line-strong bg-surface-1 text-subtle',
          // Automatisch = gestrichelter Rand, von Hand = durchgezogen
          who && !manual && 'border-dashed',
          s.uncertain && 'border-dashed border-warning',
          selected.has(s.id) && 'ring-2 ring-accent',
          !matches(s, filter, cast) && 'opacity-30',
        )}
        style={{
          ...box,
          height: LANE - 8,
          // Helle Tönung statt Vollfarbe: Der Name bleibt in beiden Farbschemata lesbar
          ...(who
            ? {
                backgroundColor: `color-mix(in oklab, ${who.color} 28%, var(--hw-surface-1))`,
                ...(s.uncertain ? {} : { borderColor: who.color }),
              }
            : {}),
          backgroundImage: s.overlap ? STRIPES : undefined,
        }}
      >
        {box.width > 14 && who ? <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: who.color }} /> : null}
        {s.uncertain && box.width > 24 ? <span className="text-warning">?</span> : null}
        {box.width > 30 ? <span className="truncate">{label}</span> : null}
        {who && !manual && box.width > 120 ? <span className="ml-auto text-[0.62rem] text-subtle">auto</span> : null}
      </div>
    )
  })
})

function RangeOverlay({
  range,
  pps,
  live,
  onEdge,
}: {
  range: [number, number]
  pps: number
  live: boolean
  onEdge: (edge: 0 | 1, e: PointerEvent<HTMLElement>) => void
}) {
  const [a, b] = range
  return (
    <div
      data-testid="range-overlay"
      className={cn('pointer-events-none absolute z-10 border-x-2 border-accent bg-accent/15', live && 'border-dashed')}
      style={{ left: a * pps, width: Math.max(2, (b - a) * pps), top: RULER, bottom: 0 }}
      aria-hidden
    >
      {([0, 1] as const).map((edge) => (
        <span
          key={edge}
          data-testid={edge ? 'range-end' : 'range-start'}
          onPointerDown={(e) => onEdge(edge, e)}
          className={cn(
            'pointer-events-auto absolute top-0 flex h-6 w-5 cursor-ew-resize touch-none items-center justify-center bg-accent text-[0.6rem] text-accent-fg',
            edge ? 'left-full rounded-r-md' : a * pps < 20 ? 'left-0' : 'right-full rounded-l-md',
          )}
        >
          ⋮
        </span>
      ))}
    </div>
  )
}

/** Drei Spuren auf einer Zeitachse: gemeinsamer Scrollbereich, Zoom, Abspielposition und Auswahl. */
export function Tracks({
  ref,
  projectId,
  source,
  trackIds,
  segments,
  revision,
  cast,
  mode,
  filter,
  selected,
  active,
  hits,
  range,
  duration,
  zoom,
  follow,
  touchMark,
  idBase,
  onZoom,
  onFollow,
  onSeek,
  onPick,
  onPlay,
  onRange,
  onKeyDown,
}: {
  ref: Ref<TimelineApi>
  projectId: string
  source: Source
  trackIds: string[]
  segments: TimelineSegment[]
  revision: string
  cast: Cast
  mode: SpeakerMode
  filter: EditorFilter
  selected: Set<string>
  active: string | null
  hits: Set<string> | null
  range: [number, number] | null
  duration: number
  zoom: number
  follow: boolean
  /** Ziehen mit dem Finger markiert, statt zu scrollen */
  touchMark: boolean
  idBase: string
  onZoom: (z: number) => void
  onFollow: (on: boolean) => void
  onSeek: (t: number) => void
  onPick: (id: string, kind: PickKind) => void
  onPlay: (id: string) => void
  onRange: (a: number, b: number) => void
  onKeyDown: (e: KeyboardEvent<HTMLElement>) => void
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const [view, setView] = useState({ left: 0, width: 800 })
  const [drag, setDrag] = useState<[number, number] | null>(null)
  const player = usePlayer()
  const pps = (view.width / duration) * zoom
  const total = Math.max(view.width, Math.floor(duration * pps))
  /** Zeit, die nach dem Zoomen an derselben Stelle stehen soll */
  const anchor = useRef<{ t: number; px: number } | null>(null)
  /** Zuletzt vom Programm gesetzter Scrollwert – alles andere ist Scrollen von Hand */
  const own = useRef<number | null>(null)

  const setScroll = useCallback((x: number) => {
    const el = scroller.current
    if (!el) return
    el.scrollLeft = x
    own.current = el.scrollLeft
  }, [])

  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const measure = () => setView({ left: el.scrollLeft, width: Math.max(200, el.clientWidth) })
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useLayoutEffect(() => {
    const a = anchor.current
    if (!a) return
    anchor.current = null
    setScroll(anchoredScroll(a.t, a.px, pps))
  }, [pps, setScroll])

  const zoomTo = useCallback(
    (z: number, px?: number) => {
      const next = Math.max(1, Math.min(maxZoom(duration, view.width), z))
      const el = scroller.current
      if (!el || next === zoom) return
      let at = px
      if (at === undefined) {
        // Ohne Maus: Abspielposition, wenn sichtbar – sonst die Mitte
        const head = trackIds.some((id) => player.isCurrent(id)) ? (player.audio?.currentTime ?? 0) * pps - el.scrollLeft : -1
        at = head >= 0 && head <= el.clientWidth ? head : el.clientWidth / 2
      }
      anchor.current = { t: (el.scrollLeft + at) / pps, px: at }
      onZoom(next)
    },
    [duration, view.width, zoom, pps, onZoom, player, trackIds],
  )

  // Strg/⌘ + Mausrad zoomt um den Zeiger (React registriert Radereignisse passiv, daher von Hand)
  const wheel = useRef(zoomTo)
  useLayoutEffect(() => {
    wheel.current = (z, px) => zoomTo(z, px)
  })
  const zoomRef = useRef(zoom)
  useLayoutEffect(() => {
    zoomRef.current = zoom
  })
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      wheel.current(zoomRef.current * (e.deltaY < 0 ? 1.25 : 0.8), e.clientX - el.getBoundingClientRect().left)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [])

  useImperativeHandle(
    ref,
    () => ({
      zoomBy: (n) => zoomTo(zoom * 2 ** n),
      fit: () => {
        anchor.current = { t: 0, px: 0 }
        onZoom(1)
      },
      reveal: (a, b = a, center = false) => {
        const el = scroller.current
        if (!el) return
        const l = el.scrollLeft / pps
        const r = (el.scrollLeft + el.clientWidth) / pps
        if (!center && a >= l && b <= r) return
        // Passt die Stelle ganz ins Bild, mittig zeigen – sonst ihren Anfang
        const room = Math.max(el.clientWidth * 0.15, (el.clientWidth - (b - a) * pps) / 2)
        setScroll(a * pps - room)
      },
      focus: () => list.current?.focus({ preventScroll: true }),
    }),
    [zoomTo, zoom, pps, onZoom, setScroll],
  )

  const onFrame = (t: number) => {
    const el = scroller.current
    if (!el || !follow || !player.playing || drag) return
    const x = t * pps - el.scrollLeft
    if (x < 0 || x > el.clientWidth * 0.9) setScroll(t * pps - el.clientWidth * 0.1)
  }

  const from = Math.max(0, (view.left - 60) / pps)
  const to = (view.left + view.width + 60) / pps
  // Wörter nur für den sichtbaren Ausschnitt laden, in festen Stücken
  const w0 = Math.floor(from / WORD_CHUNK) * WORD_CHUNK
  const w1 = Math.ceil(to / WORD_CHUNK) * WORD_CHUNK
  const words = useQuery({
    queryKey: qk.editorWords(projectId, source.id, revision, w0, w1),
    queryFn: () => speakerApi.words(source.id, w0, w1),
    enabled: pps >= WORD_PPS && w1 > w0,
    placeholderData: (prev) => prev,
  })
  const wordMap = useMemo(() => (words.data?.source_id === source.id ? words.data.words : {}), [words.data, source.id])

  const timeAt = (clientX: number) => {
    const el = scroller.current
    if (!el) return 0
    return Math.max(0, Math.min(duration, (clientX - el.getBoundingClientRect().left + el.scrollLeft) / pps))
  }

  /** Ziehen: erst ab 5 Pixeln ein Bereich, darunter bleibt es ein Klick. */
  const press = useRef<{ x: number; t: number; fixed: number | null; moved: boolean } | null>(null)
  const suppressClick = useRef(false)
  const begin = (e: PointerEvent<HTMLElement>, fixed: number | null = null) => {
    suppressClick.current = false
    if (e.button !== 0 || (e.pointerType === 'touch' && !touchMark && fixed === null)) return
    press.current = { x: e.clientX, t: timeAt(e.clientX), fixed, moved: fixed !== null }
    if (fixed !== null) {
      e.stopPropagation()
      e.preventDefault()
      scroller.current?.setPointerCapture?.(e.pointerId)
    }
  }
  const move = (e: PointerEvent<HTMLElement>) => {
    const p = press.current
    const el = scroller.current
    if (!p || !el) return
    if (!p.moved && Math.abs(e.clientX - p.x) < 5) return
    // Erst beim Ziehen festhalten – sonst käme ein einfacher Klick nicht mehr beim Abschnitt an
    if (!p.moved) scroller.current?.setPointerCapture?.(e.pointerId)
    p.moved = true
    // Am Rand weiterscrollen
    const x = e.clientX - el.getBoundingClientRect().left
    if (x > el.clientWidth - 16) el.scrollLeft += 24
    else if (x < 16) el.scrollLeft -= 24
    const t = timeAt(e.clientX)
    const o = p.fixed ?? p.t
    setDrag([Math.min(o, t), Math.max(o, t)])
  }
  const end = (e: PointerEvent<HTMLElement>) => {
    const p = press.current
    press.current = null
    scroller.current?.releasePointerCapture?.(e.pointerId)
    setDrag(null)
    if (!p) return
    // Danach wirken Escape, Pfeile und Ziffern sofort – auch nach dem Ziehen auf der Audiospur
    list.current?.focus({ preventScroll: true })
    if (p.moved) {
      suppressClick.current = true
      const t = timeAt(e.clientX)
      const o = p.fixed ?? p.t
      if (e.type !== 'pointercancel' && Math.abs(t - o) > 0.01) onRange(Math.min(o, t), Math.max(o, t))
    }
  }
  const blockAt = (e: MouseEvent) => (e.target as HTMLElement).closest<HTMLElement>('[data-segment-id]')
  const click = (e: MouseEvent<HTMLElement>) => {
    if (suppressClick.current) {
      suppressClick.current = false
      return
    }
    const id = blockAt(e)?.dataset.segmentId
    if (id) {
      list.current?.focus({ preventScroll: true })
      onPick(id, e.shiftKey ? 'range' : e.ctrlKey || e.metaKey ? 'toggle' : 'single')
      return
    }
    const box = scroller.current?.getBoundingClientRect()
    // Freie Fläche in Lineal und Audiospur springt, in den Zuordnungsspuren passiert nichts
    if (box && e.clientY - box.top < RULER + AUDIO) onSeek(timeAt(e.clientX))
  }

  const separate = mode === 'separate'
  const height = RULER + AUDIO + TEXT + LANE * (separate ? 2 : 1)
  const step = tickStep(pps)
  const ticks: number[] = []
  for (let k = Math.max(0, Math.floor(from / step)); k * step <= Math.min(to, duration); k++) ticks.push(k * step)
  const blocks = { segments, cast, filter, selected, pps, from, to }
  const activeShown = !!active && segments.some((s) => s.id === active && s.end >= from && s.start <= to)
  const label = 'flex items-center px-2 text-xs font-semibold sm:px-3'

  return (
    <div className="flex overflow-hidden rounded-xl border border-line bg-surface-1" data-testid="editor-tracks">
      <div className="w-[5.5rem] shrink-0 border-r border-line bg-surface-2 sm:w-32" data-testid="track-names">
        <div style={{ height: RULER }} />
        <div style={{ height: AUDIO }} className="flex flex-col justify-center gap-0.5 px-2 sm:px-3">
          <span className="text-xs font-semibold">Audio</span>
          <span className="line-clamp-2 text-[0.68rem] leading-tight break-words text-muted" title={source.original_filename}>
            {source.display_name}
          </span>
          <span className="text-[0.68rem] text-muted tabular-nums">{formatClock(duration)}</span>
        </div>
        <div style={{ height: TEXT }} className={cn(label, 'border-t border-line')}>
          Transkript
        </div>
        {separate ? (
          <>
            <div style={{ height: LANE }} className={cn(label, 'border-t border-line')}>
              Sprecher
            </div>
            <div style={{ height: LANE }} className={label}>
              Rolle
            </div>
          </>
        ) : (
          <div style={{ height: LANE }} className={cn(label, 'border-t border-line')}>
            Zuordnung
          </div>
        )}
      </div>
      <div
        ref={scroller}
        data-testid="editor-scroller"
        className={cn('hw-scroll min-w-0 flex-1 overflow-x-auto overflow-y-hidden select-none', touchMark && 'touch-none')}
        onScroll={(e) => {
          const el = e.currentTarget
          if (follow && player.playing && own.current !== null && Math.abs(el.scrollLeft - own.current) > 2) onFollow(false)
          setView({ left: el.scrollLeft, width: Math.max(200, el.clientWidth) })
        }}
        onPointerDown={(e) => begin(e)}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={end}
        onClick={click}
        onDoubleClick={(e) => {
          const id = blockAt(e)?.dataset.segmentId
          if (id) onPlay(id)
        }}
      >
        <div className="relative" style={{ width: total, height }}>
          <div className="absolute inset-x-0 top-0 cursor-pointer border-b border-line" style={{ height: RULER }} aria-hidden>
            {ticks.map((t) => (
              <span key={t} className="absolute top-1 border-l border-line-strong pl-1 text-[0.65rem] text-subtle tabular-nums" style={{ left: t * pps }}>
                {step < 1 ? formatTimecode(t).slice(3, -2) : formatClock(t)}
              </span>
            ))}
          </div>
          <div className="absolute inset-x-0 cursor-crosshair" style={{ top: RULER, height: AUDIO }} data-testid="track-audio">
            <Wave source={source} left={view.left} width={view.width} pps={pps} duration={duration} />
          </div>
          <div
            ref={list}
            role="listbox"
            tabIndex={0}
            aria-multiselectable
            aria-label={`Abschnitte in „${source.display_name}“`}
            aria-activedescendant={activeShown ? `${idBase}-${active}` : undefined}
            onKeyDown={onKeyDown}
            className="absolute inset-x-0 border-t border-line"
            style={{ top: RULER + AUDIO, height: TEXT }}
            data-testid="track-text"
          >
            <TextBlocks {...blocks} mode={mode} active={active} hits={hits} idBase={idBase} words={wordMap} />
          </div>
          <div className="absolute inset-x-0 border-t border-line" style={{ top: RULER + AUDIO + TEXT, height: LANE }} data-testid="track-assignment">
            <AssignBlocks {...blocks} kind={separate ? 'speaker' : 'both'} />
          </div>
          {separate ? (
            <div className="absolute inset-x-0" style={{ top: RULER + AUDIO + TEXT + LANE, height: LANE }}>
              <AssignBlocks {...blocks} kind="role" />
            </div>
          ) : null}
          <CurrentPassage trackIds={trackIds} segments={segments} pps={pps} top={RULER + AUDIO} />
          {drag || range ? (
            <RangeOverlay
              range={drag ?? (range as [number, number])}
              live={!!drag}
              pps={pps}
              onEdge={(edge, e) => range && begin(e, edge ? range[0] : range[1])}
            />
          ) : null}
          <Playhead trackIds={trackIds} pps={pps} onFrame={onFrame} />
        </div>
      </div>
    </div>
  )
}
