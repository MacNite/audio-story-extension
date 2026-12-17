import { describe, expect, it, vi } from 'vitest'
import type { EventSourceLike, LiveMode, Timers } from './live'
import { LiveConnection } from './live'

class FakeEventSource implements EventSourceLike {
  readyState = 0
  onopen: ((ev: Event) => unknown) | null = null
  onerror: ((ev: Event) => unknown) | null = null
  closed = false
  private readonly listeners = new Map<string, ((ev: MessageEvent) => void)[]>()
  constructor(readonly url: string) {}
  addEventListener(type: string, listener: (ev: MessageEvent) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener])
  }
  close(): void {
    this.closed = true
    this.readyState = 2
  }
  emit(type: string, data: unknown, id = ''): void {
    const ev = { data: JSON.stringify(data), lastEventId: id } as MessageEvent
    for (const l of this.listeners.get(type) ?? []) l(ev)
  }
  fail(closed = true): void {
    if (closed) this.readyState = 2
    this.onerror?.(new Event('error'))
  }
}

/** Manuell gesteuerte Zeitgeber. */
function manualTimers() {
  let seq = 0
  const pending = new Map<number, () => void>()
  const timers: Timers = {
    setTimeout: (fn) => {
      seq += 1
      pending.set(seq, fn)
      return seq
    },
    clearTimeout: (id) => void pending.delete(id as number),
  }
  const runAll = () => {
    const fns = [...pending.values()]
    pending.clear()
    for (const fn of fns) fn()
  }
  return { timers, runAll, count: () => pending.size }
}

function setup() {
  const sources: FakeEventSource[] = []
  const modes: LiveMode[] = []
  const events: unknown[] = []
  const t = manualTimers()
  const onPoll = vi.fn(() => Promise.resolve())
  const onResync = vi.fn()
  const conn = new LiveConnection({
    url: '/api/events',
    onEvent: (e) => events.push(e),
    onPoll,
    onResync,
    onModeChange: (m) => modes.push(m),
    createEventSource: (url) => {
      const es = new FakeEventSource(url)
      sources.push(es)
      return es
    },
    timers: t.timers,
    maxErrors: 3,
  })
  return { conn, sources, modes, events, t, onPoll, onResync }
}

describe('LiveConnection', () => {
  it('verbindet sich, meldet „live“ und reicht Ereignisse weiter', () => {
    const { conn, sources, modes, events } = setup()
    conn.start()
    expect(modes).toEqual(['connecting'])
    sources[0].emit('hello', {}, '1-0')
    expect(conn.currentMode).toBe('live')
    sources[0].emit('job', { job: { id: 'j1' } }, '2-0')
    expect(events).toEqual([{ job: { id: 'j1' }, type: 'job' }])
  })

  it('setzt nach Abbruch mit der letzten Ereignis-ID fort', () => {
    const { conn, sources, t } = setup()
    conn.start()
    sources[0].emit('hello', {}, '5-1')
    sources[0].fail()
    t.runAll()
    expect(sources).toHaveLength(2)
    expect(sources[1].url).toBe('/api/events?last_event_id=5-1')
  })

  it('fällt nach wiederholten Fehlern auf Abfragen zurück und synchronisiert nach Erholung', async () => {
    const { conn, sources, t, onPoll, onResync } = setup()
    conn.start()
    sources[0].emit('hello', {})
    for (let i = 0; i < 3; i++) {
      sources[sources.length - 1].fail()
      t.runAll()
    }
    expect(conn.currentMode).toBe('polling')
    await Promise.resolve()
    expect(onPoll).toHaveBeenCalled()
    // späterer SSE-Versuch gelingt
    t.runAll()
    const latest = sources[sources.length - 1]
    latest.emit('hello', {})
    expect(conn.currentMode).toBe('live')
    expect(onResync).toHaveBeenCalled()
  })

  it('stop schließt die Verbindung und beendet alle Zeitgeber', () => {
    const { conn, sources, t } = setup()
    conn.start()
    conn.stop()
    expect(sources[0].closed).toBe(true)
    expect(conn.currentMode).toBe('stopped')
    expect(t.count()).toBe(0)
  })
})
