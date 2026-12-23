import { useMutation, useQuery } from '@tanstack/react-query'
import { Combine, Minus, Plus, Split, X } from 'lucide-react'
import { memo, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { speakerApi, transcriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Source, Speaker, SpeakerTimelineData, TimelineSegment } from '../../../api/types'
import { usePlayer, usePlayerTime } from '../../../components/player/PlayerContext'
import { Button, IconButton } from '../../../components/ui/Button'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Checkbox, Select } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { cn } from '../../../lib/cn'
import { formatClock, plural } from '../../../lib/format'
import { sourceTrack } from '../common'
import { rangeSelect, visibleRange } from './speakerLogic'
import { useSpeakerActions } from './useSpeakerActions'

const LANE = 34
const NONE = '-'
const ZOOMS = [1, 2, 4, 8, 16, 32, 64]
const OVERLAP_STRIPES = 'repeating-linear-gradient(45deg, transparent 0 4px, rgb(0 0 0 / 0.35) 4px 7px)'

function describe(s: TimelineSegment, name: string): string {
  const flags = [s.uncertain && 'unsicher', s.overlap && 'gleichzeitige Sprache', s.manual && 'von Hand zugeordnet'].filter(Boolean)
  return `${formatClock(s.start)}, ${name}${flags.length ? ` (${flags.join(', ')})` : ''}: ${s.text}`
}

function Playhead({ trackId, pps }: { trackId: string; pps: number }) {
  const player = usePlayer()
  const t = usePlayerTime()
  if (!player.isCurrent(trackId)) return null
  return <div className="pointer-events-none absolute inset-y-0 z-10 w-0.5 bg-danger" style={{ left: t * pps }} aria-hidden />
}

/** Nur der sichtbare Ausschnitt wird gezeichnet – auch lange Folgen bleiben flüssig. */
const Bars = memo(function Bars({
  data,
  lanes,
  colors,
  names,
  pps,
  from,
  to,
  selected,
  active,
  idBase,
  onPick,
}: {
  data: SpeakerTimelineData
  lanes: Map<string, number>
  colors: Map<string, string>
  names: Map<string, string>
  pps: number
  from: number
  to: number
  selected: Set<string>
  active: string | null
  idBase: string
  onPick: (s: TimelineSegment, e: { shiftKey: boolean; toggle: boolean }) => void
}) {
  const [i, j] = visibleRange(data.segments, from, to)
  return (
    <>
      {data.turns.map(([a, b, sid]) =>
        b < from || a > to || !lanes.has(sid) ? null : (
          <div
            key={`${a}-${sid}`}
            aria-hidden
            className="absolute h-1 rounded-full opacity-50"
            style={{ left: a * pps, width: Math.max(1, (b - a) * pps), top: (lanes.get(sid) ?? 0) * LANE + LANE - 6, backgroundColor: colors.get(sid) }}
          />
        ),
      )}
      {data.segments.slice(i, j).map((s) => {
        const lane = s.speaker_id ?? NONE
        const on = selected.has(s.id)
        return (
          <div
            key={s.id}
            id={`${idBase}-${s.id}`}
            role="option"
            aria-selected={on}
            aria-label={describe(s, names.get(lane) ?? 'Nicht zugeordnet')}
            title={describe(s, names.get(lane) ?? 'Nicht zugeordnet')}
            data-testid="timeline-segment"
            data-segment-id={s.id}
            onClick={(e) => onPick(s, { shiftKey: e.shiftKey, toggle: e.ctrlKey || e.metaKey })}
            className={cn(
              'absolute cursor-pointer rounded-[4px] border',
              s.uncertain ? 'border-dashed border-warning' : 'border-transparent',
              on && 'ring-2 ring-fg ring-offset-1 ring-offset-surface-1',
              active === s.id && 'outline-2 outline-offset-1 outline-focus',
            )}
            style={{
              left: s.start * pps,
              width: Math.max(3, (s.end - s.start) * pps - 1),
              top: (lanes.get(lane) ?? 0) * LANE + 5,
              height: LANE - 14,
              backgroundColor: s.speaker_id ? colors.get(s.speaker_id) : 'var(--hw-wave)',
              backgroundImage: s.overlap ? OVERLAP_STRIPES : undefined,
              opacity: s.uncertain ? 0.65 : 1,
            }}
          />
        )
      })}
    </>
  )
})

/** Zeitleiste einer Folge: Spur je Stimme, anklicken = anhören, mehrere markieren = gemeinsam zuordnen. */
export function SpeakerTimeline({
  projectId,
  sources,
  speakers,
  sourceId,
  focusAt,
  onSourceChange,
  onCompare,
}: {
  projectId: string
  sources: Source[]
  speakers: Speaker[]
  sourceId: string | null
  /** Stelle, die beim Öffnen gezeigt werden soll (Sekunden) */
  focusAt: number | null
  onSourceChange: (id: string) => void
  onCompare: (a: string, b: string) => void
}) {
  const player = usePlayer()
  const toast = useToast()
  const idBase = useId()
  const { refreshAll } = useSpeakerActions(projectId)
  const current = sourceId && sources.some((s) => s.id === sourceId) ? sourceId : (sources[0]?.id ?? null)
  const source = sources.find((s) => s.id === current)
  const q = useQuery({
    queryKey: qk.speakerTimeline(projectId, current ?? '-'),
    queryFn: () => speakerApi.timeline(current as string),
    enabled: !!current,
  })
  const scroller = useRef<HTMLDivElement>(null)
  const [view, setView] = useState({ left: 0, width: 800 })
  const [zoomPick, setZoom] = useState<number | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [marking, setMarking] = useState(false)
  const [active, setActive] = useState<string | null>(null)
  const [laneSel, setLaneSel] = useState<string[]>([])
  const [target, setTarget] = useState('')

  const data = q.data
  const duration = Math.max(data?.duration ?? source?.duration_s ?? 0, data?.segments.at(-1)?.end ?? 0, 1)
  // Zu einer gesuchten Stelle gleich so weit hineinzoomen, dass etwa zwei Minuten sichtbar sind
  const zoom = zoomPick ?? (focusAt != null ? (ZOOMS.find((z) => duration / z <= 150) ?? 64) : 1)
  const pps = (view.width / duration) * zoom
  const byId = useMemo(() => new Map(speakers.map((s) => [s.id, s])), [speakers])
  const laneList = useMemo(() => {
    const sec = new Map<string, number>()
    for (const s of data?.segments ?? []) sec.set(s.speaker_id ?? NONE, (sec.get(s.speaker_id ?? NONE) ?? 0) + s.end - s.start)
    return [...sec.keys()].sort((a, b) => Number(a === NONE) - Number(b === NONE) || (sec.get(b) ?? 0) - (sec.get(a) ?? 0))
  }, [data])
  const lanes = useMemo(() => new Map(laneList.map((id, i) => [id, i])), [laneList])
  const colors = useMemo(() => new Map(speakers.map((s) => [s.id, s.color])), [speakers])
  const names = useMemo(() => new Map([...speakers.map((s) => [s.id, s.name] as const), [NONE, 'Nicht zugeordnet'] as const]), [speakers])

  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const measure = () => setView({ left: el.scrollLeft, width: Math.max(200, el.clientWidth) })
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [data])

  const scrollTo = (t: number, z = zoom) => {
    const el = scroller.current
    if (el) el.scrollLeft = t * (el.clientWidth / duration) * z - el.clientWidth / 3
  }
  // Einmal zur gewünschten Stelle springen, sobald Daten und Breite feststehen
  const jumped = useRef<string | null>(null)
  useEffect(() => {
    const key = `${current}:${focusAt}`
    if (!data || focusAt == null || jumped.current === key) return
    jumped.current = key
    const el = scroller.current
    if (el) el.scrollLeft = focusAt * pps - el.clientWidth / 3
  }, [data, focusAt, current, pps])

  const zoomBy = (d: number) => {
    const el = scroller.current
    const mid = el ? (el.scrollLeft + el.clientWidth / 2) / pps : 0
    const next = ZOOMS[Math.max(0, Math.min(ZOOMS.length - 1, ZOOMS.indexOf(zoom) + d))]
    setZoom(next)
    requestAnimationFrame(() => {
      const box = scroller.current
      if (box) box.scrollLeft = mid * (box.clientWidth / duration) * next - box.clientWidth / 2
    })
  }

  const play = (s: TimelineSegment) => source && player.playAt(sourceTrack(source), s.start, s.end)
  const toggle = (id: string) =>
    setSelected((prev) => {
      const n = new Set(prev)
      if (!n.delete(id)) n.add(id)
      return n
    })
  const pick = (s: TimelineSegment, e: { shiftKey: boolean; toggle: boolean }) => {
    if (e.shiftKey && active && data) {
      const ids = rangeSelect(data.segments, active, s.id)
      setSelected((prev) => new Set([...prev, ...ids]))
    } else if (e.toggle || marking) toggle(s.id)
    else play(s)
    setActive(s.id)
  }

  const clear = () => {
    setSelected(new Set())
    setTarget('')
  }
  const chosen = (data?.segments ?? []).filter((s) => selected.has(s.id))
  const owners = new Set(chosen.map((s) => s.speaker_id))
  const only = owners.size === 1 ? [...owners][0] : null
  const wholeSpeaker = only != null && byId.get(only)?.segments === chosen.length
  const ok = (msg: string) => {
    toast.success(msg, 'Mit „Rückgängig“ zurücknehmbar.')
    clear()
    void refreshAll()
  }
  const assign = useMutation({
    mutationFn: () => transcriptApi.bulkAssign({ segment_ids: chosen.map((s) => s.id), speaker_id: target }),
    onSuccess: (r) => ok(`${plural(r.updated, 'Abschnitt', 'Abschnitte')} neu zugeordnet`),
  })
  const split = useMutation({
    mutationFn: () => speakerApi.split(only as string, chosen.map((s) => s.id)),
    onSuccess: (r) => ok(`Neuer Sprecher „${r.name}“ abgetrennt`),
  })

  const onKey = (e: KeyboardEvent) => {
    if (!data?.segments.length) return
    const segs = data.segments
    const at = segs.findIndex((s) => s.id === active)
    const go = (i: number) => {
      e.preventDefault()
      const s = segs[Math.max(0, Math.min(segs.length - 1, i))]
      setActive(s.id)
      if (s.start < view.left / pps || s.end > (view.left + view.width) / pps) scrollTo(s.start)
    }
    const lane = (d: 1 | -1) => {
      let i = at + d
      while (i >= 0 && i < segs.length && segs[i].speaker_id !== segs[at]?.speaker_id) i += d
      if (i >= 0 && i < segs.length) go(i)
      else e.preventDefault()
    }
    if (e.key === 'ArrowRight') go(at + 1)
    else if (e.key === 'ArrowLeft') go(at < 0 ? 0 : at - 1)
    else if (e.key === 'ArrowDown') lane(1)
    else if (e.key === 'ArrowUp') lane(-1)
    else if (e.key === 'Home') go(0)
    else if (e.key === 'End') go(segs.length - 1)
    else if (e.key === 'Enter' && at >= 0) {
      e.preventDefault()
      play(segs[at])
    } else if (e.key === ' ' && at >= 0) {
      e.preventDefault()
      toggle(segs[at].id)
    } else if (e.key === 'Escape' && selected.size) {
      e.preventDefault()
      clear()
    }
  }

  if (!sources.length) return <EmptyState title="Noch keine Zeitleiste">Sie erscheint nach der ersten Sprechererkennung.</EmptyState>
  const step = [5, 10, 30, 60, 120, 300, 600, 1200].find((s) => s * pps >= 70) ?? 1800
  const from = view.left / pps - 30 / pps
  const to = (view.left + view.width + 30) / pps
  const ticks: number[] = []
  for (let t = Math.max(0, Math.floor(from / step) * step); t <= Math.min(to, duration); t += step) ticks.push(t)
  const activeVisible = !!active && data?.segments.some((s) => s.id === active && s.end >= from && s.start <= to)

  return (
    <section aria-label="Zeitleiste der Sprecher" className="space-y-3" data-testid="speaker-timeline">
      <div className="flex flex-wrap items-center gap-2">
        <Select
          aria-label="Folge"
          className="w-auto max-w-full py-1.5"
          value={current ?? ''}
          onChange={(e) => {
            clear()
            setActive(null)
            setLaneSel([])
            setZoom(1)
            onSourceChange(e.target.value)
          }}
        >
          {sources.map((s) => (
            <option key={s.id} value={s.id}>
              {s.display_name}
            </option>
          ))}
        </Select>
        <IconButton size="sm" label="Verkleinern" disabled={zoom === 1} onClick={() => zoomBy(-1)}>
          <Minus className="size-4" aria-hidden />
        </IconButton>
        <span className="w-10 text-center text-xs text-muted tabular-nums">{zoom}×</span>
        <IconButton size="sm" label="Vergrößern" disabled={zoom === 64} onClick={() => zoomBy(1)}>
          <Plus className="size-4" aria-hidden />
        </IconButton>
        <Checkbox checked={marking} onCheckedChange={setMarking} label="Mehrere markieren" testId="timeline-mark" />
        {laneSel.length === 2 ? (
          <Button size="sm" variant="primary" icon={<Combine className="size-3.5" aria-hidden />} onClick={() => onCompare(laneSel[0], laneSel[1])}>
            Zwei Spuren vergleichen
          </Button>
        ) : null}
      </div>
      <p className="text-xs text-muted">
        Anklicken spielt den Abschnitt ab. Umschalt+Klick markiert einen Bereich. Tastatur: Pfeile wählen, Eingabe hört, Leertaste markiert.
        Gestrichelt = unsicher, gestreift = gleichzeitige Sprache.
      </p>

      {selected.size ? (
        <div className="sticky top-2 z-20 flex flex-wrap items-center gap-2 rounded-xl border border-accent/40 bg-surface-1 p-3 shadow-card" data-testid="timeline-selection">
          <span className="text-sm font-semibold">{selected.size} markiert</span>
          <Select aria-label="Markierte zuordnen an" className="w-auto min-w-44 flex-1 py-1.5 sm:flex-none" value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">Zuordnen an …</option>
            {speakers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Select>
          <Button size="sm" variant="primary" disabled={!target} loading={assign.isPending} onClick={() => assign.mutate()}>
            Zuordnen
          </Button>
          <Button
            size="sm"
            icon={<Split className="size-3.5" aria-hidden />}
            disabled={!only || wholeSpeaker}
            title={!only ? 'Abschnitte eines einzigen Sprechers markieren' : wholeSpeaker ? 'Mindestens ein Abschnitt muss beim Sprecher bleiben' : undefined}
            loading={split.isPending}
            onClick={() => split.mutate()}
          >
            Als neuen Sprecher
          </Button>
          <IconButton size="sm" label="Markierung aufheben" onClick={clear}>
            <X className="size-4" aria-hidden />
          </IconButton>
          {assign.error || split.error ? <ErrorBox error={assign.error ?? split.error} compact className="w-full" /> : null}
        </div>
      ) : null}

      {q.isPending ? <Spinner label="Zeitleiste wird geladen …" /> : null}
      {q.error ? <ErrorBox error={q.error} onRetry={() => void q.refetch()} /> : null}
      {data ? (
        <div className="flex overflow-hidden rounded-xl border border-line bg-surface-1">
          <div className="w-32 shrink-0 border-r border-line pt-6 sm:w-48">
            {laneList.map((id) => {
              const on = laneSel.includes(id)
              return id === NONE ? (
                <p key={id} style={{ height: LANE }} className="flex items-center px-2 text-xs text-muted">
                  Nicht zugeordnet
                </p>
              ) : (
                <button
                  key={id}
                  type="button"
                  aria-pressed={on}
                  title="Zwei Spuren wählen, um sie zu vergleichen"
                  onClick={() => setLaneSel((p) => (on ? p.filter((x) => x !== id) : [...p, id].slice(-2)))}
                  style={{ height: LANE }}
                  className={cn('flex w-full items-center gap-1.5 px-2 text-left text-xs font-medium hover:bg-surface-2', on && 'bg-accent-soft')}
                >
                  <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: colors.get(id) }} aria-hidden />
                  <span className="truncate">{names.get(id)}</span>
                </button>
              )
            })}
          </div>
          <div ref={scroller} className="hw-scroll min-w-0 flex-1 overflow-x-auto" onScroll={(e) => setView({ left: e.currentTarget.scrollLeft, width: Math.max(200, e.currentTarget.clientWidth) })}>
            <div className="relative" style={{ width: Math.floor(duration * pps) }}>
              <div className="relative h-6 border-b border-line" aria-hidden>
                {ticks.map((t) => (
                  <span key={t} className="absolute top-1 border-l border-line pl-1 text-[0.65rem] text-subtle" style={{ left: t * pps }}>
                    {formatClock(t)}
                  </span>
                ))}
              </div>
              <div
                role="listbox"
                tabIndex={0}
                aria-multiselectable
                aria-label={`Abschnitte in „${source?.display_name ?? ''}“`}
                aria-activedescendant={activeVisible ? `${idBase}-${active}` : undefined}
                onKeyDown={onKey}
                className="relative"
                style={{ height: laneList.length * LANE }}
              >
                {laneList.map((id, i) =>
                  i % 2 ? <div key={id} className="absolute inset-x-0 bg-surface-2" style={{ top: i * LANE, height: LANE }} aria-hidden /> : null,
                )}
                <Bars
                  data={data}
                  lanes={lanes}
                  colors={colors}
                  names={names}
                  pps={pps}
                  from={from}
                  to={to}
                  selected={selected}
                  active={active}
                  idBase={idBase}
                  onPick={pick}
                />
                {source ? <Playhead trackId={sourceTrack(source).id} pps={pps} /> : null}
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  )
}
