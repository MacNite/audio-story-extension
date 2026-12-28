import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react'

export interface PlayerChapter {
  title: string
  start: number
}

export interface Track {
  /** Eindeutiger Schlüssel, z. B. „source:<id>“ */
  id: string
  url: string
  title: string
  subtitle?: string
  chapters?: PlayerChapter[]
  /** Quelle mit vorberechneter Wellenform (Peaks vom Server) */
  peaksSourceId?: string
  duration?: number
  /** Optional: Download-Link */
  download?: string
}

export interface LoadOptions {
  startAt?: number
  endAt?: number
  autoplay?: boolean
}

interface PlayerControls {
  track: Track | null
  playing: boolean
  duration: number
  rate: number
  error: string | null
  audio: HTMLAudioElement | null
  load: (track: Track, opts?: LoadOptions) => void
  play: () => void
  pause: () => void
  toggle: () => void
  seek: (t: number) => void
  setRate: (r: number) => void
  stop: () => void
  /** Spielt einen Track; ist er bereits geladen, wird nur gesprungen. */
  playAt: (track: Track, t: number, endAt?: number) => void
  isCurrent: (id: string) => boolean
  /** Spielt genau diese Bereiche nacheinander (Lücken werden übersprungen), auf Wunsch wiederholt. */
  playRanges: (track: Track, ranges: [number, number][], loop?: boolean) => void
  /** Wiederholung während der laufenden Bereichswiedergabe umschalten. */
  setLoop: (on: boolean) => void
  /** Beendet eine Bereichswiedergabe; normale Wiedergabe läuft weiter. */
  stopRanges: () => void
}

interface RangePlan {
  ranges: [number, number][]
  at: number
  loop: boolean
}

/** Kleiner Speicher für die Abspielposition – vermeidet Neurendern der ganzen App. */
class TimeStore {
  private t = 0
  private readonly subs = new Set<() => void>()
  get = () => this.t
  set(t: number) {
    if (Math.abs(t - this.t) < 0.02) return
    this.t = t
    for (const s of this.subs) s()
  }
  subscribe = (fn: () => void) => {
    this.subs.add(fn)
    return () => this.subs.delete(fn)
  }
}

const ControlsCtx = createContext<PlayerControls | null>(null)
const TimeCtx = createContext<TimeStore | null>(null)

export const PLAYBACK_RATES = [0.75, 1, 1.25, 1.5, 2]

export function PlayerProvider({ children }: { children: ReactNode }) {
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const [audioEl, setAudioEl] = useState<HTMLAudioElement | null>(null)
  const [track, setTrack] = useState<Track | null>(null)
  const [playing, setPlaying] = useState(false)
  const [duration, setDuration] = useState(0)
  const [rate, setRateState] = useState(1)
  const [error, setError] = useState<string | null>(null)
  const timeStore = useMemo(() => new TimeStore(), [])
  const planRef = useRef<RangePlan | null>(null)
  const pendingStart = useRef<{ t: number; autoplay: boolean } | null>(null)
  const trackRef = useRef<Track | null>(null)
  useEffect(() => {
    trackRef.current = track
  }, [track])

  const setRef = useCallback((el: HTMLAudioElement | null) => {
    audioRef.current = el
    setAudioEl(el)
  }, [])

  useEffect(() => {
    const a = audioEl
    if (!a) return
    /** Bereichsende erreicht: nächster Bereich, von vorn oder anhalten. */
    const checkEnd = () => {
      const p = planRef.current
      if (!p || a.seeking || pendingStart.current || a.currentTime < p.ranges[p.at][1]) return
      const next = p.at + 1 < p.ranges.length ? p.at + 1 : p.loop ? 0 : -1
      if (next >= 0) {
        p.at = next
        a.currentTime = p.ranges[next][0]
        return
      }
      const end = p.ranges[p.at][1]
      planRef.current = null
      a.pause()
      a.currentTime = end
    }
    // „timeupdate“ kommt nur etwa viermal je Sekunde – für genaue Enden wird bei Bereichen je Bild geprüft
    let frame = 0
    const watch = () => {
      checkEnd()
      frame = planRef.current && !a.paused ? requestAnimationFrame(watch) : 0
    }
    const onTime = () => {
      timeStore.set(a.currentTime)
      checkEnd()
      if (planRef.current && !a.paused && !frame) frame = requestAnimationFrame(watch)
    }
    const onPlay = () => {
      setPlaying(true)
      if (planRef.current && !frame) frame = requestAnimationFrame(watch)
    }
    const onPause = () => setPlaying(false)
    const onMeta = () => {
      if (Number.isFinite(a.duration)) setDuration(a.duration)
      const p = pendingStart.current
      if (p) {
        pendingStart.current = null
        try {
          a.currentTime = p.t
        } catch {
          // ignorieren
        }
        if (p.autoplay) void a.play().catch(() => setPlaying(false))
      }
    }
    const onError = () => {
      setPlaying(false)
      if (a.getAttribute('src')) setError('Wiedergabe nicht möglich – Datei fehlt oder Sitzung abgelaufen.')
    }
    const onRate = () => setRateState(a.playbackRate)
    a.addEventListener('timeupdate', onTime)
    a.addEventListener('seeked', onTime)
    a.addEventListener('play', onPlay)
    a.addEventListener('pause', onPause)
    const onEnded = () => {
      onPause()
      // Bereich bis zum Dateiende: Das Element hält an, bevor die Endzeit erreicht ist
      const p = planRef.current
      if (!p) return
      const next = p.at + 1 < p.ranges.length ? p.at + 1 : p.loop ? 0 : -1
      if (next < 0) {
        planRef.current = null
        return
      }
      p.at = next
      a.currentTime = p.ranges[next][0]
      void a.play().catch(() => setPlaying(false))
    }
    a.addEventListener('ended', onEnded)
    a.addEventListener('loadedmetadata', onMeta)
    a.addEventListener('durationchange', onMeta)
    a.addEventListener('error', onError)
    a.addEventListener('ratechange', onRate)
    return () => {
      cancelAnimationFrame(frame)
      a.removeEventListener('timeupdate', onTime)
      a.removeEventListener('seeked', onTime)
      a.removeEventListener('play', onPlay)
      a.removeEventListener('pause', onPause)
      a.removeEventListener('ended', onEnded)
      a.removeEventListener('loadedmetadata', onMeta)
      a.removeEventListener('durationchange', onMeta)
      a.removeEventListener('error', onError)
      a.removeEventListener('ratechange', onRate)
    }
  }, [audioEl, timeStore])

  const load = useCallback(
    (t: Track, opts: LoadOptions = {}) => {
      const a = audioRef.current
      if (!a) return
      setError(null)
      planRef.current = opts.endAt != null ? { ranges: [[opts.startAt ?? 0, opts.endAt]], at: 0, loop: false } : null
      const same = trackRef.current?.id === t.id && a.getAttribute('src') === t.url
      trackRef.current = t
      setTrack(t)
      if (same) {
        if (opts.startAt != null) a.currentTime = opts.startAt
        if (opts.autoplay !== false) void a.play().catch(() => setPlaying(false))
        return
      }
      setDuration(t.duration ?? 0)
      timeStore.set(opts.startAt ?? 0)
      pendingStart.current = { t: opts.startAt ?? 0, autoplay: opts.autoplay !== false }
      a.src = t.url
      a.playbackRate = rate
      a.load()
    },
    [rate, timeStore],
  )

  const controls = useMemo<PlayerControls>(
    () => ({
      track,
      playing,
      duration,
      rate,
      error,
      audio: audioEl,
      load,
      play: () => {
        const a = audioRef.current
        if (a && a.getAttribute('src')) void a.play().catch(() => setPlaying(false))
      },
      pause: () => audioRef.current?.pause(),
      toggle: () => {
        const a = audioRef.current
        if (!a || !a.getAttribute('src')) return
        if (a.paused) void a.play().catch(() => setPlaying(false))
        else a.pause()
      },
      seek: (time: number) => {
        const a = audioRef.current
        if (!a) return
        planRef.current = null
        const max = Number.isFinite(a.duration) ? a.duration : duration || time
        a.currentTime = Math.max(0, Math.min(max, time))
        timeStore.set(a.currentTime)
      },
      setRate: (r: number) => {
        const a = audioRef.current
        if (a) a.playbackRate = r
        setRateState(r)
      },
      stop: () => {
        const a = audioRef.current
        if (a) {
          planRef.current = null
          a.pause()
          a.removeAttribute('src')
          a.load()
        }
        trackRef.current = null
        setTrack(null)
        setPlaying(false)
        setDuration(0)
        setError(null)
        timeStore.set(0)
      },
      playAt: (t: Track, time: number, endAt?: number) => load(t, { startAt: time, endAt, autoplay: true }),
      isCurrent: (id: string) => track?.id === id,
      playRanges: (t: Track, ranges: [number, number][], loop = false) => {
        const list = ranges.filter(([a, b]) => b > a)
        if (!list.length) return
        load(t, { startAt: list[0][0], autoplay: true })
        planRef.current = { ranges: list, at: 0, loop }
      },
      setLoop: (on: boolean) => {
        if (planRef.current) planRef.current.loop = on
      },
      stopRanges: () => {
        if (!planRef.current) return
        planRef.current = null
        audioRef.current?.pause()
      },
    }),
    [track, playing, duration, rate, error, audioEl, load, timeStore],
  )

  return (
    <ControlsCtx.Provider value={controls}>
      <TimeCtx.Provider value={timeStore}>
        {children}
        <audio ref={setRef} preload="metadata" className="hidden" aria-hidden data-testid="player-audio" />
      </TimeCtx.Provider>
    </ControlsCtx.Provider>
  )
}

export function usePlayer(): PlayerControls {
  const v = useContext(ControlsCtx)
  if (!v) throw new Error('PlayerProvider fehlt')
  return v
}

/** Aktuelle Abspielposition (aktualisiert bei Wiedergabe). */
export function usePlayerTime(): number {
  const store = useContext(TimeCtx)
  if (!store) throw new Error('PlayerProvider fehlt')
  return useSyncExternalStore(store.subscribe, store.get, store.get)
}
