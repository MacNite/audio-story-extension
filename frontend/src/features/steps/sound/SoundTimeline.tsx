import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AudioWaveform, Download, Pause, Pencil, Play, Repeat, VolumeX, ZoomIn } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent as RPointerEvent } from 'react'
import {
  soundApi,
  soundKeys,
  type EventPatch,
  type LaneId,
  type PlanDetail,
  type PreviewTrack,
  type SoundEvent,
  type SoundOverview,
  type Timeline,
  type TimelineEventItem,
} from '../../../api/sound'
import { InlineJob } from '../../../components/jobs/JobCard'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Select, Slider } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useProjectJobs } from '../../../hooks/useJobs'
import { cn } from '../../../lib/cn'
import { downloadUrl } from '../../../lib/download'
import { formatDateTime } from '../../../lib/format'
import { EventEditor } from './EventEditor'
import {
  LANES,
  LANE_LABEL,
  LANE_TRACK,
  durationByDrag,
  formatClock,
  formatDb,
  formatPan,
  groupByScene,
  isAudible,
  moveByDrag,
  tickStep,
  timeToX,
  toggleIn,
  trimStartByDrag,
  xToTime,
} from './soundLogic'

const LABEL_W = 148
const LANE_H = 52

type DragMode = 'move' | 'start' | 'end'
interface Drag {
  id: string
  mode: DragMode
  x0: number
  dx: number
}

/** Mehrspur-Zeitleiste einer Szene: Sprache, Geräusche, Atmosphäre, Musik. */
export function SoundTimeline({
  projectId,
  plan,
  overview,
  sceneKey,
  onSceneChange,
}: {
  projectId: string
  plan: PlanDetail
  overview: SoundOverview
  sceneKey: string | null
  onSceneChange: (key: string) => void
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const { groups } = useMemo(() => groupByScene(plan.scenes, plan.events), [plan.scenes, plan.events])
  const scene = sceneKey && groups.some((g) => g.key === sceneKey) ? sceneKey : (groups[0]?.key ?? null)
  const [pps, setPps] = useState(40)
  const [muted, setMuted] = useState<Set<LaneId>>(new Set())
  const [solo, setSolo] = useState<Set<LaneId>>(new Set())
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [drag, setDrag] = useState<Drag | null>(null)
  const [editing, setEditing] = useState<SoundEvent | null>(null)
  const [snap, setSnap] = useState(true)
  const tl = useQuery({
    queryKey: soundKeys.timeline(projectId, plan.id, scene ?? '-'),
    queryFn: () => soundApi.timeline(plan.id, scene as string),
    enabled: !!scene,
  })
  const jobs = useProjectJobs(projectId)
  const previewJob = (jobs.data ?? []).find(
    (j) => j.kind === 'sound_preview' && j.params.scene_key === scene && j.params.plan_id === plan.id && (isActive(j) || j.status === 'failed'),
  )
  const refresh = () => void qc.invalidateQueries({ queryKey: ['p', projectId] })
  const patch = useMutation({
    mutationFn: ({ id, body }: { id: string; body: EventPatch }) => soundApi.patchEvent(id, body),
    onSuccess: refresh,
    onError: (err: unknown) => toast.error(err instanceof Error ? err.message : 'Änderung nicht gespeichert'),
  })
  const preview = useMutation({
    mutationFn: () => soundApi.preview(plan.id, scene as string),
    onSuccess: (job) => {
      upsertJob(qc, job)
      toast.success('Szenenvorschau wird erzeugt')
    },
  })

  const data = tl.data
  const urls = previewUrls(plan.id, data?.preview ?? null)
  const player = useStems(urls, muted, solo)
  const byId = useMemo(() => new Map(plan.events.map((e) => [e.id, e])), [plan.events])
  const selected = selectedId ? byId.get(selectedId) ?? null : null

  if (!scene) return <EmptyState title="Keine Szenen">Die freigegebene Skriptfassung enthält keine Blöcke.</EmptyState>
  const duration = Math.max(data?.duration ?? 0, 1)
  const width = Math.ceil(timeToX(duration + 2, pps))
  const step = tickStep(pps)
  const ticks = Array.from({ length: Math.floor((duration + 2) / step) + 1 }, (_, i) => i * step)

  const commitDrag = (d: Drag, item: TimelineEventItem) => {
    const ev = byId.get(d.id)
    if (!ev || Math.abs(d.dx) < 3) return
    let dxs = xToTime(d.dx, pps)
    if (snap) dxs = Math.round(dxs * 10) / 10
    let body: EventPatch
    if (d.mode === 'move') body = moveByDrag(ev, dxs)
    else if (d.mode === 'start') body = trimStartByDrag(ev, dxs)
    else body = durationByDrag((item.end ?? 0) - (item.start ?? 0), dxs)
    patch.mutate({ id: ev.id, body })
  }

  const onKey = (e: KeyboardEvent, item: TimelineEventItem) => {
    const ev = byId.get(item.id)
    if (!ev) return
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      const d = (e.shiftKey ? 1 : 0.1) * (e.key === 'ArrowLeft' ? -1 : 1)
      patch.mutate({ id: ev.id, body: moveByDrag(ev, d) })
    } else if (e.key === 'Enter') {
      e.preventDefault()
      setEditing(ev)
    } else if (e.key === 'm' || e.key === 'M') {
      patch.mutate({ id: ev.id, body: { muted: !ev.muted } })
    }
  }

  return (
    <section className="space-y-4" aria-labelledby="sound-timeline-h" data-testid="sound-timeline">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-[min(100%,18rem)] flex-1">
          <h2 id="sound-timeline-h" className="font-display text-lg font-semibold">
            Zeitleiste
          </h2>
          <Select aria-label="Szene wählen" value={scene} onChange={(e) => onSceneChange(e.target.value)} className="mt-1" data-testid="timeline-scene">
            {groups.map((g) => (
              <option key={g.key} value={g.key}>
                {g.label} ({g.events.length})
              </option>
            ))}
          </Select>
        </div>
        <div className="w-56">
          <span className="hw-label inline-flex items-center gap-1">
            <ZoomIn className="size-3.5" aria-hidden /> Zoom
          </span>
          <Slider label="Zoom" value={pps} min={8} max={160} step={4} onValueChange={setPps} format={(v) => `${v} px/s`} />
        </div>
        <Checkbox checked={snap} onCheckedChange={setSnap} label="Auf 0,1 s einrasten" />
        <Button
          icon={<AudioWaveform className="size-4" aria-hidden />}
          loading={preview.isPending}
          disabled={!!previewJob && isActive(previewJob)}
          onClick={() => preview.mutate()}
          data-testid="make-scene-preview"
        >
          Szenenvorschau erzeugen
        </Button>
      </div>
      {previewJob ? <InlineJob job={previewJob} /> : null}
      {preview.error ? <ErrorBox error={preview.error} compact /> : null}
      {tl.error ? <ErrorBox error={tl.error} onRetry={() => void tl.refetch()} /> : null}
      {data ? (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <IconButton
              label={player.playing ? 'Anhalten' : 'Abspielen'}
              variant="primary"
              disabled={!urls}
              onClick={() => player.toggle()}
              data-testid="timeline-play"
            >
              {player.playing ? <Pause className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
            </IconButton>
            <span className="font-mono text-sm tabular-nums" data-testid="timeline-time">
              {formatClock(player.time)} / {formatClock(duration)}
            </span>
            {data.estimated ? (
              <Badge tone="warning" title="Ohne Vorschau sind Sprechzeiten geschätzt (ca. 14 Zeichen pro Sekunde).">
                <span data-testid="timeline-estimated">Geschätzte Zeiten</span>
              </Badge>
            ) : (
              <Badge tone="success">
                <span data-testid="timeline-actual">Tatsächliche Zeiten · Vorschau {formatDateTime(data.preview?.created_at ?? null)}</span>
              </Badge>
            )}
            {urls?.mix ? (
              <a
                href={downloadUrl(urls.mix) ?? urls.mix}
                download
                className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-muted hover:bg-surface-3 hover:text-fg"
                data-testid="timeline-download"
              >
                <Download className="size-4" aria-hidden />
                Mischung herunterladen
              </a>
            ) : null}
            {!urls ? <span className="text-xs text-muted">Zum Abhören erst eine Szenenvorschau erzeugen.</span> : null}
            {solo.size || muted.size ? (
              <Button size="sm" variant="ghost" onClick={() => (setMuted(new Set()), setSolo(new Set()))}>
                Mute/Solo zurücksetzen
              </Button>
            ) : null}
          </div>
          <div className="hw-card overflow-hidden" role="group" aria-label="Spuren">
            <div className="flex">
              <div className="shrink-0 border-r border-line bg-surface-2/60" style={{ width: LABEL_W }}>
                <div className="h-7 border-b border-line" />
                {LANES.map((lane) => (
                  <div key={lane} className="flex items-center gap-1 border-b border-line px-2" style={{ height: LANE_H }}>
                    <span className="min-w-0 flex-1 truncate text-xs font-semibold">{LANE_LABEL[lane]}</span>
                    <button
                      type="button"
                      aria-pressed={muted.has(lane)}
                      aria-label={`${LANE_LABEL[lane]} stummschalten`}
                      title="Stumm (Mute)"
                      onClick={() => setMuted((m) => toggleIn(m, lane))}
                      className={cn('size-6 rounded text-[0.7rem] font-bold', muted.has(lane) ? 'bg-warning text-surface-1' : 'bg-surface-3 text-muted hover:text-fg')}
                      data-testid={`lane-mute-${lane}`}
                    >
                      M
                    </button>
                    <button
                      type="button"
                      aria-pressed={solo.has(lane)}
                      aria-label={`${LANE_LABEL[lane]} solo`}
                      title="Solo"
                      onClick={() => setSolo((s) => toggleIn(s, lane))}
                      className={cn('size-6 rounded text-[0.7rem] font-bold', solo.has(lane) ? 'bg-accent text-accent-fg' : 'bg-surface-3 text-muted hover:text-fg')}
                      data-testid={`lane-solo-${lane}`}
                    >
                      S
                    </button>
                  </div>
                ))}
              </div>
              <div className="hw-scroll relative min-w-0 flex-1 overflow-x-auto" data-testid="timeline-scroll">
                <div className="relative" style={{ width }}>
                  <div
                    className="relative h-7 cursor-pointer border-b border-line bg-surface-2/40 select-none"
                    onClick={(e) => player.seek(xToTime(e.clientX - e.currentTarget.getBoundingClientRect().left, pps))}
                    aria-hidden
                  >
                    {ticks.map((t) => (
                      <span key={t} className="absolute top-0 h-full border-l border-line pl-1 text-[0.65rem] text-subtle" style={{ left: timeToX(t, pps) }}>
                        {formatClock(t)}
                      </span>
                    ))}
                  </div>
                  {LANES.map((lane) => (
                    <LaneRow
                      key={lane}
                      lane={lane}
                      data={data}
                      pps={pps}
                      audible={isAudible(lane, muted, solo)}
                      drag={drag}
                      selectedId={selectedId}
                      onSelect={setSelectedId}
                      onDragStart={(id, mode, x) => setDrag({ id, mode, x0: x, dx: 0 })}
                      onDragMove={(x) => setDrag((d) => (d ? { ...d, dx: x - d.x0 } : d))}
                      onDragEnd={(item) => {
                        if (drag) commitDrag(drag, item)
                        setDrag(null)
                      }}
                      onKey={onKey}
                    />
                  ))}
                  <div
                    className="pointer-events-none absolute top-0 bottom-0 w-px bg-danger"
                    style={{ left: timeToX(player.time, pps) }}
                    data-testid="playhead"
                    aria-hidden
                  />
                </div>
              </div>
            </div>
          </div>
          <p className="text-xs text-subtle">
            Ziehen verschiebt ein Geräusch relativ zu seinem Anker, die Ränder schneiden den Anfang bzw. setzen die Dauer.
            Tastatur: Pfeiltasten verschieben um 0,1 s (mit Umschalt 1 s), Enter öffnet das Formular, M schaltet stumm.
          </p>
          <Unplaced data={data} onEdit={(id) => setEditing(byId.get(id) ?? null)} />
          {selected ? (
            <QuickForm key={selected.id} ev={selected} onPatch={(body) => patch.mutate({ id: selected.id, body })} onEdit={() => setEditing(selected)} />
          ) : null}
        </>
      ) : tl.isPending ? (
        <Spinner />
      ) : null}
      {editing ? (
        <EventEditor key={editing.id} projectId={projectId} plan={plan} overview={overview} event={byId.get(editing.id) ?? editing} onClose={() => setEditing(null)} />
      ) : null}
    </section>
  )
}

function LaneRow({
  lane,
  data,
  pps,
  audible,
  drag,
  selectedId,
  onSelect,
  onDragStart,
  onDragMove,
  onDragEnd,
  onKey,
}: {
  lane: LaneId
  data: Timeline
  pps: number
  audible: boolean
  drag: Drag | null
  selectedId: string | null
  onSelect: (id: string) => void
  onDragStart: (id: string, mode: DragMode, x: number) => void
  onDragMove: (x: number) => void
  onDragEnd: (item: TimelineEventItem) => void
  onKey: (e: KeyboardEvent, item: TimelineEventItem) => void
}) {
  const isBlocks = lane === 'narrator' || lane === 'voices'
  return (
    <div className={cn('relative border-b border-line', !audible && 'opacity-40')} style={{ height: LANE_H }} data-testid={`lane-${lane}`}>
      {isBlocks
        ? data.lanes[lane as 'narrator' | 'voices'].map((b) => (
            <div
              key={b.sid}
              className={cn(
                'absolute top-2 bottom-2 overflow-hidden rounded-md border px-1.5 py-0.5 text-[0.68rem] leading-tight',
                lane === 'narrator' ? 'border-info/40 bg-info-soft' : 'border-accent/40 bg-accent-soft',
              )}
              style={{ left: timeToX(b.start, pps), width: Math.max(4, timeToX(b.end - b.start, pps)) }}
              title={`${b.role}: ${b.text}`}
            >
              <span className="font-semibold">{b.role}</span> <span className="text-muted">{b.text}</span>
            </div>
          ))
        : data.lanes[lane as 'fx' | 'amb' | 'mus'].map((item) => {
            if (item.start === null || item.end === null) return null
            const d = drag?.id === item.id ? drag : null
            let left = timeToX(item.start, pps)
            let w = Math.max(6, timeToX(item.end - item.start, pps))
            if (d?.mode === 'move') left += d.dx
            if (d?.mode === 'start') {
              left += d.dx
              w = Math.max(6, w - d.dx)
            }
            if (d?.mode === 'end') w = Math.max(6, w + d.dx)
            const sel = selectedId === item.id
            const pointer = (mode: DragMode) => ({
              onPointerDown: (e: RPointerEvent) => {
                e.stopPropagation()
                ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
                onSelect(item.id)
                onDragStart(item.id, mode, e.clientX)
              },
              onPointerMove: (e: RPointerEvent) => {
                if (drag?.id === item.id) onDragMove(e.clientX)
              },
              onPointerUp: () => onDragEnd(item),
            })
            return (
              <div
                key={item.id}
                role="button"
                tabIndex={0}
                aria-label={`${item.description}, ${formatClock(item.start)} bis ${formatClock(item.end)}${item.muted ? ', stumm' : ''}`}
                aria-pressed={sel}
                onKeyDown={(e) => onKey(e, item)}
                onFocus={() => onSelect(item.id)}
                className={cn(
                  'absolute top-1.5 bottom-1.5 flex touch-none items-center overflow-hidden rounded-md border text-[0.68rem] leading-tight outline-none select-none focus-visible:ring-2 focus-visible:ring-focus',
                  item.has_asset ? 'border-success/50 bg-success-soft' : 'border-dashed border-warning/60 bg-warning-soft',
                  item.muted && 'opacity-50',
                  item.stale && 'ring-1 ring-warning',
                  sel && 'ring-2 ring-accent',
                )}
                style={{ left, width: w }}
                data-testid="timeline-event"
                data-event-id={item.id}
              >
                <span className="h-full w-1.5 shrink-0 cursor-ew-resize bg-black/10" {...pointer('start')} aria-hidden />
                <span className="min-w-0 flex-1 cursor-grab truncate px-1" {...pointer('move')}>
                  {item.loop ? <Repeat className="mr-0.5 inline size-3" aria-hidden /> : null}
                  {item.muted ? <VolumeX className="mr-0.5 inline size-3" aria-hidden /> : null}
                  {item.asset_title ?? item.description}
                </span>
                <span className="h-full w-1.5 shrink-0 cursor-ew-resize bg-black/10" {...pointer('end')} aria-hidden />
                {item.fade_in_ms > 0 ? (
                  <span className="pointer-events-none absolute top-0 left-0 h-full bg-gradient-to-r from-black/15 to-transparent" style={{ width: timeToX(item.fade_in_ms / 1000, pps) }} />
                ) : null}
                {item.fade_out_ms > 0 ? (
                  <span className="pointer-events-none absolute top-0 right-0 h-full bg-gradient-to-l from-black/15 to-transparent" style={{ width: timeToX(item.fade_out_ms / 1000, pps) }} />
                ) : null}
              </div>
            )
          })}
    </div>
  )
}

function Unplaced({ data, onEdit }: { data: Timeline; onEdit: (id: string) => void }) {
  const items = [...data.lanes.fx, ...data.lanes.amb, ...data.lanes.mus].filter((i) => i.start === null)
  if (!items.length) return null
  return (
    <Notice tone="warning" title="Nicht platziert">
      <ul className="mt-1 space-y-1">
        {items.map((i) => (
          <li key={i.id} className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate">{i.description}</span>
            <Button size="sm" onClick={() => onEdit(i.id)}>
              Bearbeiten
            </Button>
          </li>
        ))}
      </ul>
    </Notice>
  )
}

/** Schnellformular unter der Zeitleiste: Lautstärke, Panorama, Blenden, Loop, Stumm. */
function QuickForm({ ev, onPatch, onEdit }: { ev: SoundEvent; onPatch: (body: EventPatch) => void; onEdit: () => void }) {
  const [gain, setGain] = useState(ev.gain_db)
  const [pan, setPan] = useState(ev.pan)
  return (
    <section className="hw-card grid gap-4 p-4 md:grid-cols-2" aria-label={`Einstellungen für ${ev.description}`} data-testid="timeline-quickform">
      <div className="md:col-span-2 flex flex-wrap items-center gap-2">
        <h3 className="mr-auto text-sm font-semibold">{ev.description || ev.query_en}</h3>
        <Button size="sm" icon={<Pencil className="size-3.5" aria-hidden />} onClick={onEdit}>
          Alle Felder
        </Button>
      </div>
      <div>
        <span className="hw-label">Lautstärke</span>
        <Slider label="Lautstärke" value={gain} min={-40} max={6} step={0.5} onValueChange={setGain} onValueCommit={(v) => onPatch({ gain_db: v })} format={formatDb} />
      </div>
      <div>
        <span className="hw-label">Panorama</span>
        <Slider label="Panorama" value={pan} min={-1} max={1} step={0.05} onValueChange={setPan} onValueCommit={(v) => onPatch({ pan: v })} format={formatPan} />
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-2 md:col-span-2">
        <Checkbox checked={ev.loop} onCheckedChange={(v) => onPatch({ loop: v })} label="Loop" />
        <Checkbox checked={ev.muted} onCheckedChange={(v) => onPatch({ muted: v })} label="Stumm" />
        <Checkbox checked={ev.duck} onCheckedChange={(v) => onPatch({ duck: v })} label="Ducking" />
        <Checkbox checked={ev.fade_in_ms > 0} onCheckedChange={(v) => onPatch({ fade_in_ms: v ? 500 : 0 })} label="Einblenden (0,5 s)" />
        <Checkbox checked={ev.fade_out_ms > 0} onCheckedChange={(v) => onPatch({ fade_out_ms: v ? 800 : 0 })} label="Ausblenden (0,8 s)" />
      </div>
    </section>
  )
}

// ----------------------------------------------------------------------------- Stem-Wiedergabe
function previewUrls(planId: string, preview: Timeline['preview']): Partial<Record<PreviewTrack, string>> | null {
  if (!preview) return null
  const out: Partial<Record<PreviewTrack, string>> = {}
  for (const name of Object.keys(preview.tracks) as PreviewTrack[]) out[name] = soundApi.previewUrl(planId, preview.key, name)
  return out
}

/**
 * Spielt die Stems der Szenenvorschau synchron ab. Ohne Mute/Solo ist nur die gemasterte Mischung hörbar;
 * sonst die einzelnen Spuren gemäß Mute/Solo. Alle Elemente laufen mit, damit Umschalten lückenlos ist.
 */
function useStems(urls: Partial<Record<PreviewTrack, string>> | null, muted: ReadonlySet<LaneId>, solo: ReadonlySet<LaneId>) {
  const els = useRef<Partial<Record<PreviewTrack, HTMLAudioElement>>>({})
  const [playing, setPlaying] = useState(false)
  const [time, setTime] = useState(0)
  const key = urls ? Object.values(urls).join('|') : ''

  useEffect(() => {
    const created: Partial<Record<PreviewTrack, HTMLAudioElement>> = {}
    if (urls && typeof Audio !== 'undefined') {
      for (const [name, url] of Object.entries(urls) as [PreviewTrack, string][]) {
        const a = new Audio(url)
        a.preload = 'auto'
        created[name] = a
      }
      const master = created.mix ?? Object.values(created)[0]
      master?.addEventListener('ended', () => setPlaying(false))
    }
    els.current = created
    return () => {
      for (const a of Object.values(created)) {
        a.pause()
        a.src = ''
      }
      setPlaying(false)
      setTime(0)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- neu laden nur bei anderen Dateien
  }, [key])

  // Mute/Solo anwenden
  useEffect(() => {
    const all = muted.size === 0 && solo.size === 0
    const e = els.current
    if (e.mix) e.mix.muted = !all
    for (const lane of LANES) {
      const a = e[LANE_TRACK[lane]]
      if (a) a.muted = all ? true : !isAudible(lane, muted, solo)
    }
    if (!e.mix && all) for (const lane of LANES) if (e[LANE_TRACK[lane]]) e[LANE_TRACK[lane]]!.muted = false
  }, [muted, solo, key])

  // Wiedergabekopf und Gleichlauf
  useEffect(() => {
    if (!playing) return
    let raf = 0
    let last = 0
    const tick = (ts: number) => {
      const e = els.current
      const master = e.mix ?? Object.values(e)[0]
      if (master) {
        setTime(master.currentTime)
        if (ts - last > 250) {
          last = ts
          for (const a of Object.values(e)) if (a !== master && Math.abs(a.currentTime - master.currentTime) > 0.06) a.currentTime = master.currentTime
        }
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing])

  const toggle = () => {
    const all = Object.values(els.current)
    if (!all.length) return
    if (playing) {
      for (const a of all) a.pause()
      setPlaying(false)
    } else {
      for (const a of all) a.currentTime = time
      void Promise.all(all.map((a) => a.play())).then(
        () => setPlaying(true),
        () => setPlaying(false),
      )
    }
  }
  const seek = (t: number) => {
    const v = Math.max(0, t)
    for (const a of Object.values(els.current)) a.currentTime = v
    setTime(v)
  }
  return { playing, time, toggle, seek }
}

