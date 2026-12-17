import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import { RequestSequencer, SaveCoordinator } from './saveCoordinator'

function deferred<T = void>() {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const tick = () => new Promise((r) => setTimeout(r, 0))

describe('SaveCoordinator', () => {
  it('meldet laufende Speicherungen und danach „gespeichert“', async () => {
    const c = new SaveCoordinator(undefined, () => 42)
    const d = deferred()
    const p = c.run('a', () => d.promise)
    expect(c.getSnapshot()).toMatchObject({ state: 'saving', running: 1 })
    d.resolve()
    await p
    expect(c.getSnapshot()).toMatchObject({ state: 'saved', running: 0, lastSavedAt: 42 })
  })

  it('lässt Fehler stehen, bis ein neuer Versuch gelingt – auch während der Wiederholung', async () => {
    const c = new SaveCoordinator()
    await c.run('block:1:text', () => Promise.reject(new ApiError(500, 'Server nicht erreichbar.', 'Später erneut versuchen.')))
    expect(c.getSnapshot().state).toBe('error')
    expect(c.getSnapshot().errors['block:1:text']).toEqual({ message: 'Server nicht erreichbar.', hint: 'Später erneut versuchen.' })

    const retry = deferred()
    const p = c.run('block:1:text', () => retry.promise)
    expect(c.getSnapshot().errors['block:1:text']).toBeDefined()
    retry.resolve()
    await p
    expect(c.getSnapshot().errors).toEqual({})
    expect(c.getSnapshot().state).toBe('saved')
  })

  it('ignoriert Ergebnisse älterer Versuche desselben Schlüssels', async () => {
    const c = new SaveCoordinator()
    const old = deferred()
    const pOld = c.run('k', () => old.promise)
    await c.run('k', () => Promise.resolve()) // neuerer Versuch gelingt
    old.reject(new Error('alt'))
    await pOld
    expect(c.getSnapshot().errors).toEqual({}) // alter Fehlschlag trägt keinen Fehler ein

    const old2 = deferred()
    const pOld2 = c.run('k', () => old2.promise)
    await c.run('k', () => Promise.reject(new Error('neu')))
    old2.resolve()
    await pOld2
    expect(c.getSnapshot().errors.k?.message).toBe('neu') // alter Erfolg löscht neueren Fehler nicht
  })

  it('wiederholt fehlgeschlagene Speicherungen mit retryAll', async () => {
    const c = new SaveCoordinator()
    const fn = vi.fn().mockRejectedValueOnce(new Error('weg')).mockResolvedValueOnce(undefined)
    await c.run('x', fn)
    expect(c.getSnapshot().state).toBe('error')
    c.retryAll()
    await tick()
    expect(fn).toHaveBeenCalledTimes(2)
    expect(c.getSnapshot().state).toBe('saved')
  })

  it('flushAll speichert wartende Eingaben sofort und wartet auf laufende Anfragen', async () => {
    const c = new SaveCoordinator()
    const request = deferred()
    let queued = true
    c.setQueued('feld', true)
    c.register('feld', () => {
      if (!queued) return undefined
      queued = false
      c.setQueued('feld', false)
      return c.run('block:1:text', () => request.promise)
    })
    expect(c.getSnapshot().state).toBe('saving')

    let done: boolean | null = null
    const flushing = c.flushAll().then((ok) => (done = ok))
    await tick()
    expect(c.getSnapshot().running).toBe(1)
    expect(done).toBeNull() // wartet noch auf die Antwort
    request.resolve()
    await flushing
    expect(done).toBe(true)
  })

  it('flushAll meldet Fehlschläge – die Freigabe bleibt gesperrt', async () => {
    const c = new SaveCoordinator()
    const request = deferred()
    void c.run('block:1:direction', () => request.promise)
    const flushing = c.flushAll()
    request.reject(new Error('Verbindung unterbrochen'))
    expect(await flushing).toBe(false)
    expect(c.getSnapshot().errors['block:1:direction']?.message).toBe('Verbindung unterbrochen')
    // Fremde Fehler (anderer Schritt) lassen sich herausfiltern
    expect(await c.flushAll((key) => key.startsWith('segment:'))).toBe(true)
  })

  it('verwirft Fehler, wenn die Eingabe auf den gespeicherten Stand zurückgesetzt wurde', async () => {
    const c = new SaveCoordinator()
    const late = deferred()
    void c.run('k', () => Promise.reject(new Error('x')))
    await tick()
    const pLate = c.run('k', () => late.promise)
    c.dismiss('k')
    expect(c.getSnapshot().errors).toEqual({})
    late.reject(new Error('spät'))
    await pLate
    expect(c.getSnapshot().errors).toEqual({})
  })

  it('benachrichtigt Abonnenten und meldet Felder beim Abmelden ab', () => {
    const c = new SaveCoordinator()
    const listener = vi.fn()
    const unsubscribe = c.subscribe(listener)
    const unregister = c.register('f', () => undefined)
    c.setQueued('f', true)
    c.setQueued('f', true) // keine doppelte Meldung
    expect(listener).toHaveBeenCalledTimes(1)
    unregister()
    expect(c.getSnapshot().queued).toBe(0)
    unsubscribe()
    c.setQueued('g', true)
    expect(listener).toHaveBeenCalledTimes(2)
  })
})

describe('RequestSequencer', () => {
  it('führt Anfragen einer Gruppe nacheinander aus – auch nach einem Fehler', async () => {
    const seq = new RequestSequencer()
    const order: string[] = []
    const first = deferred()
    const a = seq.run('block', async () => {
      order.push('a:start')
      await first.promise
      order.push('a:ende')
    })
    const b = seq.run('block', async () => {
      order.push('b:start')
    })
    await tick()
    expect(order).toEqual(['a:start'])
    first.reject(new Error('kaputt'))
    await expect(a).rejects.toThrow('kaputt')
    await b
    expect(order).toEqual(['a:start', 'b:start'])
  })

  it('erkennt veraltete Antworten: nur die neueste Anfrage darf ihre Antwort anwenden', async () => {
    const seq = new RequestSequencer()
    const applied: string[] = []
    const slow = deferred()
    const first = seq.run('block', async (t) => {
      await slow.promise
      if (t.isLatest()) applied.push('alt')
    })
    const second = seq.run('block', async (t) => {
      if (t.isLatest()) applied.push('neu')
    })
    slow.resolve()
    await Promise.all([first, second])
    expect(applied).toEqual(['neu'])
  })

  it('lässt verschiedene Gruppen parallel laufen', async () => {
    const seq = new RequestSequencer()
    const blocker = deferred()
    const started: string[] = []
    void seq.run('a', async () => {
      started.push('a')
      await blocker.promise
    })
    await seq.run('b', async () => {
      started.push('b')
    })
    expect(started).toEqual(['a', 'b'])
    blocker.resolve()
  })
})
