import { Pause, Play } from 'lucide-react'
import { useSyncExternalStore } from 'react'
import { IconButton } from '../../../components/ui/Button'

/**
 * Kurze Hörprobe (Geräusch, Suchtreffer). Ein gemeinsames Audio-Element: Eine neue Probe stoppt die
 * vorige. Online-Treffer werden über den Server geladen – der Browser spricht nie direkt mit Anbietern.
 */
class PreviewStore {
  readonly audio: HTMLAudioElement | null = typeof Audio !== 'undefined' ? new Audio() : null
  private url: string | null = null
  private playing = false
  private error: string | null = null
  private readonly subs = new Set<() => void>()
  private snap = { url: null as string | null, playing: false, error: null as string | null }

  constructor() {
    const a = this.audio
    if (!a) return
    a.preload = 'none'
    a.addEventListener('play', () => this.set(true))
    a.addEventListener('pause', () => this.set(false))
    a.addEventListener('ended', () => this.set(false))
    a.addEventListener('error', () => {
      this.error = 'Hörprobe konnte nicht geladen werden.'
      this.set(false)
    })
  }

  private set(playing: boolean) {
    this.playing = playing
    this.snap = { url: this.url, playing: this.playing, error: this.error }
    for (const s of this.subs) s()
  }

  subscribe = (fn: () => void) => {
    this.subs.add(fn)
    return () => this.subs.delete(fn)
  }

  get = () => this.snap

  toggle(url: string) {
    const a = this.audio
    if (!a) return
    if (this.url === url && this.playing) {
      a.pause()
      return
    }
    if (this.url !== url) {
      this.url = url
      this.error = null
      a.src = url
    }
    void a.play().catch(() => {
      this.error = 'Hörprobe konnte nicht abgespielt werden.'
      this.set(false)
    })
  }
}

const store = new PreviewStore()

export function PreviewButton({ url, label, testId }: { url: string; label: string; testId?: string }) {
  const s = useSyncExternalStore(store.subscribe, store.get, store.get)
  const active = s.url === url && s.playing
  const err = s.url === url && !!s.error
  return (
    <IconButton
      label={active ? `${label} anhalten` : `${label} anhören`}
      size="sm"
      variant="secondary"
      onClick={() => store.toggle(url)}
      data-testid={testId}
      data-state={active ? 'playing' : err ? 'error' : 'idle'}
      className={err ? 'text-danger' : undefined}
    >
      {active ? <Pause className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
    </IconButton>
  )
}
