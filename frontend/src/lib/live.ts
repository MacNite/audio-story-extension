import type { LiveEvent } from '../api/types'

/**
 * Live-Verbindung über Server-Sent Events mit automatischem Rückfall auf Abfragen (Polling).
 *
 * - SSE verbindet sich selbst neu und setzt per Last-Event-ID fort.
 * - Nach `maxErrors` Fehlern in Folge wird auf Polling (alle `pollIntervalMs`) umgeschaltet.
 * - Im Polling-Modus wird regelmäßig versucht, SSE wiederherzustellen.
 * - Nach einer Wiederverbindung wird `onResync` aufgerufen (verpasste Ereignisse nachladen).
 */
export type LiveMode = 'connecting' | 'live' | 'polling' | 'offline' | 'stopped'

export interface EventSourceLike {
  readonly readyState: number
  onopen: ((ev: Event) => unknown) | null
  onerror: ((ev: Event) => unknown) | null
  addEventListener(type: string, listener: (ev: MessageEvent) => void): void
  close(): void
}

export interface Timers {
  setTimeout(fn: () => void, ms: number): unknown
  clearTimeout(id: unknown): void
}

export interface LiveOptions {
  url: string
  onEvent: (ev: LiveEvent) => void
  /** Wird im Polling-Modus periodisch aufgerufen; Ablehnung → Modus „offline“. */
  onPoll: () => Promise<void>
  onResync?: () => void
  onModeChange?: (mode: LiveMode) => void
  createEventSource?: (url: string) => EventSourceLike
  maxErrors?: number
  pollIntervalMs?: number
  retrySseMs?: number
  reconnectDelayMs?: number
  timers?: Timers
}

const CLOSED = 2
const EVENT_TYPES = ['job', 'project'] as const

const defaultTimers: Timers = {
  setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
  clearTimeout: (id) => globalThis.clearTimeout(id as ReturnType<typeof setTimeout>),
}

export class LiveConnection {
  private readonly opts: Required<Omit<LiveOptions, 'onResync' | 'onModeChange'>> &
    Pick<LiveOptions, 'onResync' | 'onModeChange'>
  private es: EventSourceLike | null = null
  private errors = 0
  private mode: LiveMode = 'stopped'
  private pollTimer: unknown = null
  private retryTimer: unknown = null
  private reconnectTimer: unknown = null
  private lastEventId: string | null = null
  private hadConnection = false
  private needsResync = false
  private stopped = true

  constructor(options: LiveOptions) {
    this.opts = {
      createEventSource: (url) => new EventSource(url, { withCredentials: true }) as unknown as EventSourceLike,
      maxErrors: 3,
      pollIntervalMs: 3000,
      retrySseMs: 30000,
      reconnectDelayMs: 3000,
      timers: defaultTimers,
      ...options,
    }
  }

  get currentMode(): LiveMode {
    return this.mode
  }

  get errorCount(): number {
    return this.errors
  }

  start(): void {
    if (!this.stopped) return
    this.stopped = false
    this.errors = 0
    this.connect()
  }

  stop(): void {
    this.stopped = true
    this.closeSse()
    this.clearTimer('pollTimer')
    this.clearTimer('retryTimer')
    this.clearTimer('reconnectTimer')
    this.setMode('stopped')
  }

  private setMode(mode: LiveMode): void {
    if (mode === this.mode) return
    this.mode = mode
    this.opts.onModeChange?.(mode)
  }

  private clearTimer(name: 'pollTimer' | 'retryTimer' | 'reconnectTimer'): void {
    if (this[name] != null) {
      this.opts.timers.clearTimeout(this[name])
      this[name] = null
    }
  }

  private urlWithResume(): string {
    if (!this.lastEventId) return this.opts.url
    const sep = this.opts.url.includes('?') ? '&' : '?'
    return `${this.opts.url}${sep}last_event_id=${encodeURIComponent(this.lastEventId)}`
  }

  private closeSse(): void {
    if (this.es) {
      this.es.onopen = null
      this.es.onerror = null
      this.es.close()
      this.es = null
    }
  }

  private connect(): void {
    if (this.stopped) return
    this.closeSse()
    if (this.mode !== 'polling' && this.mode !== 'offline') this.setMode('connecting')
    let es: EventSourceLike
    try {
      es = this.opts.createEventSource(this.urlWithResume())
    } catch {
      this.handleError()
      return
    }
    this.es = es
    es.onopen = () => this.handleOpen()
    es.onerror = (ev) => {
      // Eigene „error“-Nachrichten des Servers kommen als MessageEvent mit Daten.
      void ev
      this.handleError()
    }
    es.addEventListener('hello', (ev) => {
      this.track(ev)
      this.handleOpen()
    })
    for (const type of EVENT_TYPES) {
      es.addEventListener(type, (ev) => {
        this.track(ev)
        this.handleOpen()
        try {
          const parsed = JSON.parse(String(ev.data)) as LiveEvent
          this.opts.onEvent({ ...parsed, type: parsed.type ?? type })
        } catch {
          // fehlerhafte Nachricht ignorieren
        }
      })
    }
  }

  private track(ev: MessageEvent): void {
    if (ev.lastEventId) this.lastEventId = ev.lastEventId
  }

  private handleOpen(): void {
    if (this.stopped) return
    const wasDegraded = this.mode === 'polling' || this.mode === 'offline' || this.needsResync
    this.errors = 0
    this.clearTimer('pollTimer')
    this.clearTimer('retryTimer')
    this.clearTimer('reconnectTimer')
    this.setMode('live')
    if (this.hadConnection && wasDegraded) this.opts.onResync?.()
    this.needsResync = false
    this.hadConnection = true
  }

  private handleError(): void {
    if (this.stopped) return
    this.errors += 1
    this.needsResync = true
    if (this.mode === 'polling' || this.mode === 'offline') {
      // SSE-Wiederherstellung ist fehlgeschlagen – weiter abfragen, später erneut versuchen.
      this.closeSse()
      this.scheduleSseRetry()
      return
    }
    if (this.errors >= this.opts.maxErrors) {
      this.closeSse()
      this.startPolling()
      return
    }
    // Browser verbindet sich bei CLOSED nicht selbst neu → manuell nach kurzer Pause.
    if (!this.es || this.es.readyState === CLOSED) {
      this.closeSse()
      this.clearTimer('reconnectTimer')
      this.reconnectTimer = this.opts.timers.setTimeout(() => {
        this.reconnectTimer = null
        this.connect()
      }, this.opts.reconnectDelayMs)
    } else {
      this.setMode('connecting')
    }
  }

  private startPolling(): void {
    this.setMode('polling')
    void this.pollOnce()
    this.scheduleSseRetry()
  }

  private scheduleSseRetry(): void {
    if (this.retryTimer != null || this.stopped) return
    this.retryTimer = this.opts.timers.setTimeout(() => {
      this.retryTimer = null
      this.connect()
    }, this.opts.retrySseMs)
  }

  private async pollOnce(): Promise<void> {
    if (this.stopped || (this.mode !== 'polling' && this.mode !== 'offline')) return
    try {
      await this.opts.onPoll()
      if (this.mode === 'offline') this.setMode('polling')
    } catch {
      if (this.mode === 'polling') this.setMode('offline')
    }
    if (this.stopped || (this.mode !== 'polling' && this.mode !== 'offline')) return
    this.clearTimer('pollTimer')
    this.pollTimer = this.opts.timers.setTimeout(() => {
      this.pollTimer = null
      void this.pollOnce()
    }, this.opts.pollIntervalMs)
  }
}
