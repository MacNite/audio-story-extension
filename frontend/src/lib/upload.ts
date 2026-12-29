import { ApiError, errorMessage } from '../api/client'
import type { UploadInfo } from '../api/types'
import { crc32OfSlice } from './crc32'

/**
 * Fortsetzbare Uploads (Offset-basiert, ähnlich tus).
 *
 * Ablauf je Datei: Upload anlegen (oder gespeicherten fortsetzen) → Teile per PATCH mit
 * `Upload-Offset` senden → bei Konflikt/Netzfehler den verbindlichen Offset per GET holen →
 * abschließen (`complete`) → Quelle entsteht, Analyse startet.
 */
export type UploadState =
  | 'pending'
  | 'creating'
  | 'uploading'
  | 'paused'
  | 'completing'
  | 'done'
  | 'error'
  | 'cancelled'

export interface UploadItem {
  key: string
  file: File
  name: string
  size: number
  uploadId: string | null
  offset: number
  sent: number
  state: UploadState
  speed: number
  error: { message: string; hint: string | null } | null
  /** Kennung der entstandenen Quelle bzw. Audioressource */
  sourceId: string | null
  resumed: boolean
  /** Zusätzliche Audioressource: beim Hochladen gewählter Typ */
  resourceType: string | null
}

export interface UploadTransport {
  create(projectId: string, filename: string, size: number, resourceType: string | null): Promise<UploadInfo>
  get(uploadId: string): Promise<UploadInfo>
  sendChunk(
    uploadId: string,
    offset: number,
    chunk: Blob,
    onProgress: (loaded: number) => void,
    signal: AbortSignal,
  ): Promise<UploadInfo>
  complete(uploadId: string): Promise<{ id: string }>
  abort(uploadId: string): Promise<void>
}

export interface StoredUpload {
  uploadId: string
  name: string
  size: number
  lastModified: number
  savedAt: number
}

export interface KeyValueStore {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
  removeItem(key: string): void
}

export interface UploadManagerOptions {
  maxRetries?: number
  retryDelayMs?: number
  chunkSize?: number
  now?: () => number
  sleep?: (ms: number) => Promise<void>
  onSourceCreated?: (created: { id: string }) => void
  /** Bereich der gespeicherten Uploads – Quellen und Audioressourcen setzen nie gegenseitig fort */
  storeScope?: string
}

export const MAX_CHUNK = 8 * 1024 * 1024
const STORE_PREFIX = 'hoerwerk:upload:'

export function uploadStoreKey(projectId: string, file: Pick<File, 'name' | 'size' | 'lastModified'>): string {
  return `${STORE_PREFIX}${projectId}:${file.name}:${file.size}:${file.lastModified}`
}

/** Gespeicherte, noch offene Uploads eines Projekts (für Hinweise nach dem Neuladen). */
export function listStoredUploads(store: KeyValueStore & { length?: number; key?: (i: number) => string | null }, projectId: string): StoredUpload[] {
  const out: StoredUpload[] = []
  const n = typeof store.length === 'number' ? store.length : 0
  for (let i = 0; i < n; i++) {
    const k = store.key?.(i)
    if (!k || !k.startsWith(`${STORE_PREFIX}${projectId}:`)) continue
    try {
      const v = JSON.parse(store.getItem(k) ?? 'null') as StoredUpload | null
      if (v?.uploadId) out.push(v)
    } catch {
      // defekte Einträge ignorieren
    }
  }
  return out
}

export const AUDIO_EXTENSIONS = ['mp3', 'm4a', 'm4b', 'wav', 'flac', 'ogg']

export function isAllowedAudio(name: string): boolean {
  const ext = name.split('.').pop()?.toLowerCase() ?? ''
  return AUDIO_EXTENSIONS.includes(ext)
}

type Listener = (items: UploadItem[]) => void

export class UploadManager {
  private items: UploadItem[] = []
  private readonly listeners = new Set<Listener>()
  private readonly controllers = new Map<string, AbortController>()
  private active: string | null = null
  private readonly opts: Required<Omit<UploadManagerOptions, 'onSourceCreated' | 'storeScope'>> &
    Pick<UploadManagerOptions, 'onSourceCreated' | 'storeScope'>
  private lastProgress = new Map<string, { t: number; bytes: number }>()

  constructor(
    private readonly projectId: string,
    private readonly transport: UploadTransport,
    private readonly store: KeyValueStore,
    options: UploadManagerOptions = {},
  ) {
    this.opts = {
      maxRetries: 6,
      retryDelayMs: 1000,
      chunkSize: MAX_CHUNK,
      now: () => Date.now(),
      sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
      ...options,
    }
  }

  subscribe(fn: Listener): () => void {
    this.listeners.add(fn)
    fn(this.items)
    return () => this.listeners.delete(fn)
  }

  getItems(): UploadItem[] {
    return this.items
  }

  private emit(): void {
    this.items = [...this.items]
    for (const fn of this.listeners) fn(this.items)
  }

  private update(key: string, patch: Partial<UploadItem>): void {
    const idx = this.items.findIndex((i) => i.key === key)
    if (idx < 0) return
    this.items[idx] = { ...this.items[idx], ...patch }
    this.emit()
  }

  private find(key: string): UploadItem | undefined {
    return this.items.find((i) => i.key === key)
  }

  /** Dateien einreihen. Bereits laufende identische Dateien werden nicht doppelt angelegt. */
  add(files: File[], resourceType: string | null = null): UploadItem[] {
    const added: UploadItem[] = []
    for (const file of files) {
      const key = uploadStoreKey(`${this.opts.storeScope ?? ''}${this.projectId}`, file)
      const existing = this.find(key)
      if (existing && !['done', 'cancelled', 'error'].includes(existing.state)) continue
      if (existing) this.items = this.items.filter((i) => i.key !== key)
      const item: UploadItem = {
        key,
        file,
        name: file.name,
        size: file.size,
        uploadId: null,
        offset: 0,
        sent: 0,
        state: 'pending',
        speed: 0,
        error: null,
        sourceId: null,
        resumed: false,
        resourceType,
      }
      this.items.push(item)
      added.push(item)
    }
    this.emit()
    this.pump()
    return added
  }

  pause(key: string): void {
    const it = this.find(key)
    if (!it || !['pending', 'creating', 'uploading'].includes(it.state)) return
    this.controllers.get(key)?.abort()
    this.update(key, { state: 'paused', speed: 0 })
    if (this.active === key) this.active = null
    this.pump()
  }

  resume(key: string): void {
    const it = this.find(key)
    if (!it || !['paused', 'error'].includes(it.state)) return
    this.update(key, { state: 'pending', error: null })
    this.pump()
  }

  retry(key: string): void {
    this.resume(key)
  }

  async cancel(key: string): Promise<void> {
    const it = this.find(key)
    if (!it || it.state === 'done' || it.state === 'cancelled') return
    this.controllers.get(key)?.abort()
    this.update(key, { state: 'cancelled', speed: 0 })
    if (this.active === key) this.active = null
    this.store.removeItem(key)
    if (it.uploadId) {
      try {
        await this.transport.abort(it.uploadId)
      } catch {
        // Server räumt offene Uploads ohnehin später auf
      }
    }
    this.pump()
  }

  dismiss(key: string): void {
    this.items = this.items.filter((i) => i.key !== key || ['pending', 'creating', 'uploading', 'completing'].includes(i.state))
    this.emit()
  }

  /** Alle laufenden Übertragungen anhalten (z. B. beim Verlassen der Seite). */
  dispose(): void {
    for (const c of this.controllers.values()) c.abort()
    this.controllers.clear()
    this.listeners.clear()
  }

  private pump(): void {
    if (this.active) return
    const next = this.items.find((i) => i.state === 'pending')
    if (!next) return
    this.active = next.key
    void this.run(next.key).finally(() => {
      if (this.active === next.key) this.active = null
      this.pump()
    })
  }

  private stillActive(key: string): boolean {
    const it = this.find(key)
    return !!it && (it.state === 'creating' || it.state === 'uploading' || it.state === 'completing')
  }

  private save(item: UploadItem, uploadId: string): void {
    const v: StoredUpload = {
      uploadId,
      name: item.name,
      size: item.size,
      lastModified: item.file.lastModified,
      savedAt: this.opts.now(),
    }
    this.store.setItem(item.key, JSON.stringify(v))
  }

  private stored(key: string): StoredUpload | null {
    try {
      return JSON.parse(this.store.getItem(key) ?? 'null') as StoredUpload | null
    } catch {
      return null
    }
  }

  private fail(key: string, err: unknown): void {
    this.update(key, { state: 'error', error: errorMessage(err), speed: 0 })
  }

  private async run(key: string): Promise<void> {
    let item = this.find(key)
    if (!item) return
    this.update(key, { state: 'creating', error: null })
    // 1) Upload anlegen oder fortsetzen
    try {
      let info: UploadInfo | null = null
      const uploadId = item.uploadId ?? this.stored(key)?.uploadId ?? null
      if (uploadId) {
        try {
          info = await this.transport.get(uploadId)
          if (info.status === 'complete') {
            await this.finish(key, info.id)
            return
          }
          if (info.status !== 'open') info = null
          else if (!(await matchesReceived(item.file, info))) {
            // Gleicher Name und gleiche Größe, aber anderer Inhalt: nicht zusammensetzen, neu beginnen
            void this.transport.abort(info.id).catch(() => undefined)
            info = null
          } else this.update(key, { resumed: item.uploadId == null || item.resumed })
        } catch (err) {
          if (err instanceof ApiError && err.status === 404) info = null
          else throw err
        }
      }
      if (!this.stillActive(key)) return
      if (!info) {
        this.store.removeItem(key)
        info = await this.transport.create(this.projectId, item.name, item.size, item.resourceType)
        item = this.find(key)
        if (!item) return
        this.save(item, info.id)
      }
      if (!this.stillActive(key)) return
      this.update(key, { uploadId: info.id, offset: info.offset, sent: info.offset, state: 'uploading' })
      await this.sendAll(key, Math.min(info.chunk_size || this.opts.chunkSize, this.opts.chunkSize))
    } catch (err) {
      if (this.stillActive(key)) this.fail(key, err)
    }
  }

  private async sendAll(key: string, chunkSize: number): Promise<void> {
    let retries = 0
    let conflicts = 0
    for (;;) {
      const item = this.find(key)
      if (!item || item.state !== 'uploading' || !item.uploadId) return
      const uploadId = item.uploadId
      if (item.offset >= item.size) {
        await this.finish(key, uploadId)
        return
      }
      const start = item.offset
      const chunk = item.file.slice(start, Math.min(item.size, start + chunkSize))
      const ctrl = new AbortController()
      this.controllers.set(key, ctrl)
      this.lastProgress.set(key, { t: this.opts.now(), bytes: start })
      try {
        const info = await this.transport.sendChunk(
          uploadId,
          start,
          chunk,
          (loaded) => this.progress(key, start + loaded),
          ctrl.signal,
        )
        retries = 0
        conflicts = 0
        this.update(key, { offset: info.offset, sent: info.offset })
      } catch (err) {
        if (ctrl.signal.aborted || !this.stillActive(key)) return
        if (err instanceof ApiError && err.status === 409 && conflicts < 5) {
          conflicts++
          const info = await this.transport.get(uploadId)
          this.update(key, { offset: info.offset, sent: info.offset })
          continue
        }
        if (err instanceof ApiError && err.status === 404) {
          this.store.removeItem(key)
          this.update(key, {
            state: 'error',
            uploadId: null,
            offset: 0,
            sent: 0,
            error: {
              message: 'Der Upload ist auf dem Server nicht mehr vorhanden.',
              hint: '„Erneut versuchen“ startet ihn neu.',
            },
          })
          return
        }
        const transient = !(err instanceof ApiError) || err.status === 0 || err.status >= 500 || err.status === 429
        if (!transient || retries >= this.opts.maxRetries) {
          this.fail(key, err)
          return
        }
        retries++
        this.update(key, { speed: 0 })
        await this.opts.sleep(this.opts.retryDelayMs * 2 ** (retries - 1))
        if (!this.stillActive(key)) return
        try {
          const info = await this.transport.get(uploadId)
          this.update(key, { offset: info.offset, sent: info.offset })
        } catch {
          // nächster Versuch holt den Offset erneut
        }
      } finally {
        this.controllers.delete(key)
      }
    }
  }

  private progress(key: string, sent: number): void {
    const now = this.opts.now()
    const last = this.lastProgress.get(key)
    const item = this.find(key)
    if (!item) return
    let speed = item.speed
    if (last && now - last.t >= 250) {
      const inst = ((sent - last.bytes) * 1000) / (now - last.t)
      speed = speed ? speed * 0.7 + inst * 0.3 : inst
      this.lastProgress.set(key, { t: now, bytes: sent })
    }
    this.update(key, { sent, speed })
  }

  private async finish(key: string, uploadId: string): Promise<void> {
    this.update(key, { state: 'completing', speed: 0 })
    try {
      const source = await this.transport.complete(uploadId)
      this.store.removeItem(key)
      const item = this.find(key)
      this.update(key, { state: 'done', sourceId: source.id, offset: item?.size ?? 0, sent: item?.size ?? 0 })
      this.opts.onSourceCreated?.(source)
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        // unvollständig → Offset neu holen und weiter senden
        const info = await this.transport.get(uploadId)
        this.update(key, { state: 'uploading', offset: info.offset, sent: info.offset })
        await this.sendAll(key, this.opts.chunkSize)
        return
      }
      if (err instanceof ApiError && err.status < 500 && err.status !== 0) this.store.removeItem(key)
      this.fail(key, err)
    }
  }
}

/** Fortschritt einer Datei in Prozent. */
/**
 * Passt die lokal gewählte Datei zu den bereits empfangenen Bytes? Vergleicht CRC-32 über Anfang und Ende
 * des empfangenen Bereichs. Ohne Prüfwerte des Servers (ältere Version) wird wie bisher fortgesetzt.
 */
export async function matchesReceived(file: Blob, info: UploadInfo): Promise<boolean> {
  const n = info.probe_bytes ?? 0
  if (!n || !info.offset || info.head_crc32 == null || info.tail_crc32 == null) return true
  if (file.size < info.offset) return false
  const [head, tail] = await Promise.all([crc32OfSlice(file, 0, n), crc32OfSlice(file, info.offset - n, info.offset)])
  return head === info.head_crc32 && tail === info.tail_crc32
}

export function uploadPercent(item: Pick<UploadItem, 'sent' | 'size'>): number {
  return item.size > 0 ? Math.min(100, (item.sent / item.size) * 100) : 0
}
