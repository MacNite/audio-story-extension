import { errorMessage } from '../api/client'

/**
 * Abstimmung aller Speichervorgänge eines Projekts – ohne React, damit die Regeln testbar bleiben:
 *
 * * Fehler bleiben je Schlüssel stehen, bis ein neuerer Versuch für denselben Schlüssel gelingt. Ein
 *   älterer, später eintreffender Fehlschlag oder Erfolg überschreibt den neueren Stand nicht.
 * * Felder mit verzögertem Speichern melden wartende Eingaben (`setQueued`) und hinterlegen eine
 *   Flush-Funktion (`register`). `flushAll` speichert alles sofort und wartet auf laufende Anfragen –
 *   etwa vor einer Freigabe.
 */

export type SaveState = 'idle' | 'saving' | 'saved' | 'error'

export interface SaveError {
  message: string
  hint: string | null
}

export interface SaveSnapshot {
  state: SaveState
  /** Laufende Speicheranfragen */
  running: number
  /** Felder mit Eingaben, die noch auf das verzögerte Speichern warten */
  queued: number
  /** Fehlgeschlagene Speichervorgänge je Schlüssel */
  errors: Readonly<Record<string, SaveError>>
  /** Erster offener Fehler (für die Statusanzeige) */
  error: SaveError | null
  lastSavedAt: number | null
}

export interface SaveActions {
  /** Führt eine Speicheroperation aus; Fehler werden je Schlüssel gemerkt und können wiederholt werden. */
  run: <T>(key: string, fn: () => Promise<T>) => Promise<T | undefined>
  /** Wiederholt alle fehlgeschlagenen Speichervorgänge. */
  retryAll: () => void
  /** Wiederholt nur die fehlgeschlagenen Speichervorgänge, deren Schlüssel passt. */
  retryWhere: (match: (key: string) => boolean) => void
  /** Verwirft einen gemerkten Fehler, z. B. wenn die Eingabe auf den gespeicherten Stand zurückgesetzt wurde. */
  dismiss: (key: string) => void
  /** Verwirft alle gemerkten Fehler, deren Schlüssel passt. */
  dismissWhere: (match: (key: string) => boolean) => void
  /** Hinterlegt die Flush-Funktion eines Feldes; Rückgabe meldet es wieder ab. */
  register: (id: string, flush: () => unknown) => () => void
  /** Meldet, ob ein Feld Eingaben hat, deren verzögertes Speichern noch aussteht. */
  setQueued: (id: string, queued: boolean) => void
  /**
   * Speichert alle wartenden Eingaben sofort und wartet, bis keine Anfrage mehr läuft. `true`, wenn danach
   * nichts mehr aussteht und kein (zu `match` passender) Fehler offen ist.
   */
  flushAll: (match?: (key: string) => boolean) => Promise<boolean>
}

interface Failed {
  fn: () => Promise<unknown>
  error: SaveError
}

export class SaveCoordinator implements SaveActions {
  private readonly running = new Set<Promise<unknown>>()
  private readonly failed = new Map<string, Failed>()
  private readonly attempts = new Map<string, number>()
  private readonly queued = new Set<string>()
  private readonly flushers = new Map<string, () => unknown>()
  private readonly listeners = new Set<() => void>()
  private readonly toError: (err: unknown) => SaveError
  private readonly now: () => number
  private lastSavedAt: number | null = null
  private snapshot: SaveSnapshot

  constructor(toError: (err: unknown) => SaveError = errorMessage, now: () => number = () => Date.now()) {
    this.toError = toError
    this.now = now
    this.snapshot = this.compute()
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  getSnapshot = (): SaveSnapshot => this.snapshot

  run = async <T>(key: string, fn: () => Promise<T>): Promise<T | undefined> => {
    const attempt = (this.attempts.get(key) ?? 0) + 1
    this.attempts.set(key, attempt)
    const p = (async () => fn())()
    this.running.add(p)
    this.emit()
    try {
      const res = await p
      this.lastSavedAt = this.now()
      if (this.attempts.get(key) === attempt) this.failed.delete(key)
      return res
    } catch (err) {
      // Nur der neueste Versuch für diesen Schlüssel zählt
      if (this.attempts.get(key) === attempt) this.failed.set(key, { fn, error: this.toError(err) })
      return undefined
    } finally {
      this.running.delete(p)
      this.emit()
    }
  }

  retryAll = (): void => this.retryWhere(() => true)

  retryWhere = (match: (key: string) => boolean): void => {
    for (const [key, f] of [...this.failed]) if (match(key)) void this.run(key, f.fn)
  }

  dismiss = (key: string): void => {
    if (!this.failed.has(key)) return
    this.failed.delete(key)
    // Noch laufende ältere Versuche dürfen den Fehler nicht wieder eintragen
    this.attempts.set(key, (this.attempts.get(key) ?? 0) + 1)
    this.emit()
  }

  dismissWhere = (match: (key: string) => boolean): void => {
    for (const key of [...this.failed.keys()]) if (match(key)) this.dismiss(key)
  }

  register = (id: string, flush: () => unknown): (() => void) => {
    this.flushers.set(id, flush)
    return () => {
      if (this.flushers.get(id) === flush) this.flushers.delete(id)
      this.setQueued(id, false)
    }
  }

  setQueued = (id: string, queued: boolean): void => {
    if (queued === this.queued.has(id)) return
    if (queued) this.queued.add(id)
    else this.queued.delete(id)
    this.emit()
  }

  flushAll = async (match: (key: string) => boolean = () => true): Promise<boolean> => {
    for (let round = 0; round < 10; round++) {
      const flushes = [...this.flushers.values()].map((flush) => {
        try {
          return flush()
        } catch {
          return undefined
        }
      })
      await Promise.allSettled(flushes)
      if (!this.running.size) break
      await Promise.allSettled([...this.running])
    }
    return !this.running.size && !this.queued.size && ![...this.failed.keys()].some(match)
  }

  private emit() {
    this.snapshot = this.compute()
    for (const l of [...this.listeners]) l()
  }

  private compute(): SaveSnapshot {
    const errors: Record<string, SaveError> = {}
    for (const [key, f] of this.failed) errors[key] = f.error
    const first = this.failed.values().next().value?.error ?? null
    // Laufende Anfragen vor Fehlern (ein Wiederholungsversuch läuft), Fehler vor bloß wartenden Eingaben
    const state: SaveState = this.running.size
      ? 'saving'
      : this.failed.size
        ? 'error'
        : this.queued.size
          ? 'saving'
          : this.lastSavedAt
            ? 'saved'
            : 'idle'
    return {
      state,
      running: this.running.size,
      queued: this.queued.size,
      errors,
      error: first,
      lastSavedAt: this.lastSavedAt,
    }
  }
}

/** Ein Platz in der Warteschlange einer Gruppe (z. B. eines Blocks). */
export interface RequestTicket {
  /** Laufende Nummer innerhalb der Gruppe */
  readonly seq: number
  /** Wurde seither keine neuere Anfrage derselben Gruppe gestellt? Nur dann darf die Antwort angewandt werden. */
  isLatest: () => boolean
}

/**
 * Reiht Anfragen je Gruppe nacheinander ein (der Server verarbeitet sie in Eingabereihenfolge) und erkennt
 * veraltete Antworten: Ist nach einer Anfrage schon eine neuere derselben Gruppe gestellt, darf ihre Antwort
 * den lokalen Stand nicht mehr überschreiben – die neuere Antwort enthält ohnehin alles.
 */
export class RequestSequencer {
  private readonly issued = new Map<string, number>()
  private readonly tails = new Map<string, Promise<unknown>>()

  run<T>(group: string, task: (ticket: RequestTicket) => Promise<T>): Promise<T> {
    const seq = (this.issued.get(group) ?? 0) + 1
    this.issued.set(group, seq)
    const ticket: RequestTicket = { seq, isLatest: () => this.issued.get(group) === seq }
    const start = async () => task(ticket)
    const prev = this.tails.get(group)
    const result = prev ? prev.then(start, start) : start()
    const tail = result.then(
      () => undefined,
      () => undefined,
    )
    this.tails.set(group, tail)
    void tail.then(() => {
      if (this.tails.get(group) === tail) this.tails.delete(group)
    })
    return result
  }
}
