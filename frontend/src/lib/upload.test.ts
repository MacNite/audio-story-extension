import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import type { Source, UploadInfo } from '../api/types'
import { UploadManager, isAllowedAudio, listStoredUploads, uploadPercent, uploadStoreKey, type KeyValueStore, type UploadItem, type UploadTransport } from './upload'

class MemoryStore implements KeyValueStore {
  readonly map = new Map<string, string>()
  get length() {
    return this.map.size
  }
  key(i: number) {
    return [...this.map.keys()][i] ?? null
  }
  getItem(k: string) {
    return this.map.get(k) ?? null
  }
  setItem(k: string, v: string) {
    this.map.set(k, v)
  }
  removeItem(k: string) {
    this.map.delete(k)
  }
}

/** Server-Attrappe mit Offset-Logik wie die API. */
class FakeServer implements UploadTransport {
  uploads = new Map<string, UploadInfo & { data: number[] }>()
  failNext = 0
  completed: string[] = []
  private seq = 0
  async create(_p: string, filename: string, size: number) {
    this.seq += 1
    const u = { id: `u${this.seq}`, filename, size, offset: 0, status: 'open' as const, source_id: null, chunk_size: 4, data: [] }
    this.uploads.set(u.id, u)
    return { ...u }
  }
  async get(id: string) {
    const u = this.uploads.get(id)
    if (!u) throw new ApiError(404, 'weg')
    return { ...u }
  }
  async sendChunk(id: string, offset: number, chunk: Blob, onProgress: (n: number) => void) {
    if (this.failNext > 0) {
      this.failNext -= 1
      throw new ApiError(0, 'Netzwerkfehler')
    }
    const u = this.uploads.get(id)!
    if (offset !== u.offset) throw new ApiError(409, 'Offset passt nicht')
    const bytes = new Uint8Array(await chunk.arrayBuffer())
    u.data.push(...bytes)
    u.offset += bytes.length
    onProgress(bytes.length)
    return { ...u }
  }
  async complete(id: string) {
    const u = this.uploads.get(id)!
    if (u.offset < u.size) throw new ApiError(409, 'unvollständig')
    u.status = 'complete'
    this.completed.push(id)
    return { id: `s-${id}` } as Source
  }
  async abort(id: string) {
    this.uploads.delete(id)
  }
}

function waitFor(manager: UploadManager, pred: (items: UploadItem[]) => boolean): Promise<UploadItem[]> {
  return new Promise((resolve) => {
    const off = manager.subscribe((items) => {
      if (pred(items)) {
        queueMicrotask(() => off())
        resolve(items)
      }
    })
  })
}

const file = (name: string, text: string) => new File([text], name, { lastModified: 1 })

describe('Upload-Hilfen', () => {
  it('erlaubt nur unterstützte Audioformate', () => {
    expect(isAllowedAudio('Buch.M4B')).toBe(true)
    expect(isAllowedAudio('kapitel.flac')).toBe(true)
    expect(isAllowedAudio('notizen.txt')).toBe(false)
    expect(isAllowedAudio('ohne-endung')).toBe(false)
  })

  it('berechnet den Fortschritt robust', () => {
    expect(uploadPercent({ sent: 5, size: 10 })).toBe(50)
    expect(uploadPercent({ sent: 0, size: 0 })).toBeGreaterThanOrEqual(0)
  })
})

describe('UploadManager', () => {
  it('überträgt in Teilen, schließt ab und räumt den Speicher auf', async () => {
    const server = new FakeServer()
    const store = new MemoryStore()
    const m = new UploadManager('p1', server, store, { sleep: async () => {}, chunkSize: 4 })
    m.add([file('a.mp3', 'abcdefghij')])
    const items = await waitFor(m, (it) => it[0]?.state === 'done')
    expect(items[0].sourceId).toBe('s-u1')
    expect(server.uploads.get('u1')!.data).toHaveLength(10)
    expect(store.length).toBe(0)
  })

  it('wiederholt nach Netzfehlern ab dem Server-Offset', async () => {
    const server = new FakeServer()
    server.failNext = 2
    const m = new UploadManager('p1', server, new MemoryStore(), { sleep: async () => {}, chunkSize: 4 })
    m.add([file('b.mp3', '0123456789')])
    await waitFor(m, (it) => it[0]?.state === 'done')
    expect(new TextDecoder().decode(new Uint8Array(server.uploads.get('u1')!.data))).toBe('0123456789')
  })

  it('setzt einen gespeicherten Upload nach dem Neuladen fort', async () => {
    const server = new FakeServer()
    const store = new MemoryStore()
    const f = file('c.mp3', 'ABCDEFGH')
    const info = await server.create('p1', f.name, f.size)
    await server.sendChunk(info.id, 0, new Blob(['ABCD']), () => {})
    store.setItem(uploadStoreKey('p1', f), JSON.stringify({ uploadId: info.id, name: f.name, size: f.size, lastModified: 1, savedAt: 0 }))
    expect(listStoredUploads(store, 'p1')).toHaveLength(1)

    const m = new UploadManager('p1', server, store, { sleep: async () => {}, chunkSize: 4 })
    m.add([f])
    const items = await waitFor(m, (it) => it[0]?.state === 'done')
    expect(items[0].resumed).toBe(true)
    expect(server.uploads.size).toBe(1)
    expect(new TextDecoder().decode(new Uint8Array(server.uploads.get(info.id)!.data))).toBe('ABCDEFGH')
  })

  it('setzt nicht fort, wenn die gewählte Datei andere Bytes enthält', async () => {
    const server = new FakeServer()
    const store = new MemoryStore()
    const f = file('d.mp3', 'ABCDEFGH')
    const info = await server.create('p1', f.name, f.size)
    await server.sendChunk(info.id, 0, new Blob(['WXYZ']), () => {})
    // Server meldet Prüfwerte der empfangenen Bytes „WXYZ“
    const realGet = server.get.bind(server)
    server.get = async (id: string) => {
      const u = await realGet(id)
      if (id !== info.id) return u
      const { crc32 } = await import('./crc32')
      const sum = crc32(new TextEncoder().encode('WXYZ'))
      return { ...u, probe_bytes: 4, head_crc32: sum, tail_crc32: sum }
    }
    store.setItem(uploadStoreKey('p1', f), JSON.stringify({ uploadId: info.id, name: f.name, size: f.size, lastModified: 1, savedAt: 0 }))
    const m = new UploadManager('p1', server, store, { sleep: async () => {}, chunkSize: 4 })
    m.add([f])
    const items = await waitFor(m, (it) => it[0]?.state === 'done')
    expect(items[0].resumed).toBe(false)
    expect(server.uploads.has(info.id)).toBe(false) // alter Upload verworfen
    expect(new TextDecoder().decode(new Uint8Array(server.uploads.get('u2')!.data))).toBe('ABCDEFGH')
  })

  it('meldet dauerhafte Fehler verständlich', async () => {
    const server = new FakeServer()
    server.failNext = 99
    const m = new UploadManager('p1', server, new MemoryStore(), { sleep: async () => {}, chunkSize: 4, maxRetries: 2 })
    m.add([file('d.mp3', 'xyz')])
    const items = await waitFor(m, (it) => it[0]?.state === 'error')
    expect(items[0].error?.message).toBeTruthy()
  })

  it('trennt gespeicherte Uploads von Quellen und Audioressourcen', async () => {
    const server = new FakeServer()
    const store = new MemoryStore()
    const f = file('intro.mp3', 'ABCDEFGH')
    const info = await server.create('p1', f.name, f.size)
    store.setItem(uploadStoreKey('p1', f), JSON.stringify({ uploadId: info.id, name: f.name, size: f.size, lastModified: 1, savedAt: 0 }))
    const types: (string | null)[] = []
    const transport: UploadTransport = {
      create: (p, n, size, type) => {
        types.push(type)
        return server.create(p, n, size)
      },
      get: (id) => server.get(id),
      sendChunk: (id, o, c, cb) => server.sendChunk(id, o, c, cb),
      complete: (id) => server.complete(id),
      abort: (id) => server.abort(id),
    }
    const m = new UploadManager('p1', transport, store, { sleep: async () => {}, chunkSize: 4, storeScope: 'ressource:' })
    m.add([f], 'theme')
    const items = await waitFor(m, (it) => it[0]?.state === 'done')
    // Dieselbe Datei als Quelle begonnen: Die Ressource setzt diesen Upload nicht fort
    expect(items[0]).toMatchObject({ resumed: false, sourceId: 's-u2' })
    expect(types).toEqual(['theme'])
    expect(listStoredUploads(store, 'p1')).toHaveLength(1)
  })
})
