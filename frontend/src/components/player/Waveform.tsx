import { useEffect, useLayoutEffect, useRef } from 'react'
import WaveSurfer from 'wavesurfer.js'
import TimelinePlugin from 'wavesurfer.js/plugins/timeline'
import RegionsPlugin, { type Region } from 'wavesurfer.js/plugins/regions'
import { useTheme } from '../../hooks/useTheme'
import { formatClock, formatPrecise } from '../../lib/format'

function cssVar(name: string, fallback: string): string {
  if (typeof document === 'undefined') return fallback
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}

function colors() {
  return {
    wave: cssVar('--hw-wave', '#59616a'),
    progress: cssVar('--hw-wave-progress', '#2aa3a3'),
    cursor: cssVar('--hw-text', '#f4efe6'),
    muted: cssVar('--hw-text-subtle', '#a39d93'),
  }
}

const timelineStyle = (muted: string) => ({ color: muted, fontSize: '10px', fontFamily: 'inherit' })

/**
 * Wellenform des Haupt-Players: nutzt das gemeinsame <audio>-Element und vorberechnete Peaks
 * vom Server – große Dateien werden nie im Browser dekodiert.
 */
export function PlayerWaveform({
  media,
  url,
  peaks,
  duration,
  height = 44,
  label,
}: {
  media: HTMLAudioElement
  url: string
  peaks: number[]
  duration: number
  height?: number
  label: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const { theme } = useTheme()
  useEffect(() => {
    if (!ref.current || !peaks.length) return
    const c = colors()
    const ws = WaveSurfer.create({
      container: ref.current,
      media,
      height,
      waveColor: c.wave,
      progressColor: c.progress,
      cursorColor: c.cursor,
      cursorWidth: 1,
      barWidth: 2,
      barGap: 1,
      barRadius: 2,
      normalize: true,
      dragToSeek: true,
      peaks: [peaks],
      duration,
      plugins: [
        TimelinePlugin.create({
          height: 14,
          style: timelineStyle(c.muted),
          formatTimeCallback: (s) => formatClock(s),
        }),
      ],
    })
    return () => ws.destroy()
  }, [media, url, peaks, duration, height, theme])
  return <div ref={ref} role="presentation" aria-label={label} className="w-full" data-testid="player-waveform" />
}

/**
 * Nur anzeigende Wellenform (z. B. Quellenkarte). Klick → `onSeek(sekunden)`.
 * Die Abspielposition wird als Overlay gezeichnet, wenn `position` gesetzt ist.
 */
export function StaticWaveform({
  peaks,
  duration,
  height = 56,
  onSeek,
  position,
  label,
}: {
  peaks: number[]
  duration: number
  height?: number
  onSeek?: (t: number) => void
  position?: number | null
  label: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const seekRef = useRef(onSeek)
  useLayoutEffect(() => {
    seekRef.current = onSeek
  })
  const { theme } = useTheme()
  useEffect(() => {
    if (!ref.current || !peaks.length || !duration) return
    const c = colors()
    const ws = WaveSurfer.create({
      container: ref.current,
      height,
      waveColor: c.wave,
      progressColor: c.wave,
      cursorWidth: 0,
      barWidth: 2,
      barGap: 1,
      barRadius: 2,
      normalize: true,
      interact: true,
      peaks: [peaks],
      duration,
    })
    ws.on('interaction', (t) => seekRef.current?.(t))
    return () => ws.destroy()
  }, [peaks, duration, height, theme])
  const pct = position != null && duration ? Math.max(0, Math.min(100, (position / duration) * 100)) : null
  return (
    <div className="relative">
      <div ref={ref} aria-label={label} role="img" className="w-full cursor-pointer" />
      {pct != null ? (
        <div className="pointer-events-none absolute inset-y-0 w-0.5 rounded bg-accent" style={{ left: `${pct}%` }} aria-hidden />
      ) : null}
    </div>
  )
}

/**
 * Wellenform eines Ausschnitts mit verschiebbarem Bereich (Hörprobe zuschneiden).
 * `offset` ist die absolute Startzeit des Ausschnitts in der Quelle.
 */
export function RegionWaveform({
  peaks,
  offset,
  windowDuration,
  start,
  end,
  color,
  onChange,
  position,
  label,
}: {
  peaks: number[]
  offset: number
  windowDuration: number
  start: number
  end: number
  color: string
  onChange: (start: number, end: number) => void
  position?: number | null
  label: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const regionRef = useRef<Region | null>(null)
  const changeRef = useRef(onChange)
  useLayoutEffect(() => {
    changeRef.current = onChange
  })
  const { theme } = useTheme()
  const initial = useRef({ start, end })
  useEffect(() => {
    if (!ref.current || !peaks.length || !windowDuration) return
    const c = colors()
    const regions = RegionsPlugin.create()
    const ws = WaveSurfer.create({
      container: ref.current,
      height: 96,
      waveColor: c.wave,
      progressColor: c.wave,
      cursorWidth: 0,
      barWidth: 2,
      barGap: 1,
      barRadius: 2,
      normalize: true,
      interact: false,
      peaks: [peaks],
      duration: windowDuration,
      plugins: [
        regions,
        TimelinePlugin.create({
          height: 16,
          timeOffset: offset,
          style: timelineStyle(c.muted),
          formatTimeCallback: (s) => formatPrecise(s),
        }),
      ],
    })
    const make = () => {
      regions.clearRegions()
      regionRef.current = regions.addRegion({
        start: Math.max(0, initial.current.start - offset),
        end: Math.min(windowDuration, initial.current.end - offset),
        color: `${color}40`,
        drag: true,
        resize: true,
        minLength: 0.5,
      })
    }
    ws.on('ready', make)
    if (ws.getDuration()) make()
    regions.on('region-updated', (r) => {
      initial.current = { start: r.start + offset, end: r.end + offset }
      changeRef.current(r.start + offset, r.end + offset)
    })
    return () => {
      regionRef.current = null
      ws.destroy()
    }
  }, [peaks, offset, windowDuration, color, theme])

  // Externe Änderungen (Zahlenfelder) in den Bereich übernehmen
  useEffect(() => {
    const r = regionRef.current
    if (!r) return
    const s = start - offset
    const e = end - offset
    if (Math.abs(r.start - s) > 0.01 || Math.abs(r.end - e) > 0.01) {
      initial.current = { start, end }
      r.setOptions({ start: Math.max(0, s), end: Math.min(windowDuration, e) })
    }
  }, [start, end, offset, windowDuration])

  const pct =
    position != null && windowDuration
      ? Math.max(0, Math.min(100, ((position - offset) / windowDuration) * 100))
      : null
  return (
    <div className="relative">
      <div ref={ref} aria-label={label} role="img" className="w-full" />
      {pct != null && pct > 0 && pct < 100 ? (
        <div className="pointer-events-none absolute top-0 h-24 w-0.5 bg-fg" style={{ left: `${pct}%` }} aria-hidden />
      ) : null}
    </div>
  )
}
