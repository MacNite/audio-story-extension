import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useSyncExternalStore } from 'react'
import { qk } from '../api/keys'
import { UploadManager, type UploadItem } from '../lib/upload'
import { browserUploadTransport, resourceUploadTransport } from '../lib/uploadTransport'

export type UploadPurpose = 'source' | 'resource'

/** Ein Manager je Projekt und Zweck – Uploads laufen beim Wechsel zwischen Schritten weiter. */
const registry = new Map<string, UploadManager>()
const invalidators = new Map<string, () => void>()

function safeStorage(): Storage {
  try {
    const k = '__hw_probe__'
    localStorage.setItem(k, '1')
    localStorage.removeItem(k)
    return localStorage
  } catch {
    const mem = new Map<string, string>()
    return {
      getItem: (k: string) => mem.get(k) ?? null,
      setItem: (k: string, v: string) => void mem.set(k, v),
      removeItem: (k: string) => void mem.delete(k),
      clear: () => mem.clear(),
      key: (i: number) => [...mem.keys()][i] ?? null,
      get length() {
        return mem.size
      },
    } as Storage
  }
}

export function getUploadManager(projectId: string, purpose: UploadPurpose = 'source'): UploadManager {
  const key = `${purpose}:${projectId}`
  let m = registry.get(key)
  if (!m) {
    const resource = purpose === 'resource'
    m = new UploadManager(projectId, resource ? resourceUploadTransport : browserUploadTransport, safeStorage(), {
      onSourceCreated: () => invalidators.get(key)?.(),
      storeScope: resource ? 'ressource:' : '',
    })
    registry.set(key, m)
  }
  return m
}

export function useUploads(projectId: string, purpose: UploadPurpose = 'source'): { manager: UploadManager; items: UploadItem[] } {
  const qc = useQueryClient()
  const manager = getUploadManager(projectId, purpose)
  useEffect(() => {
    invalidators.set(`${purpose}:${projectId}`, () => {
      if (purpose === 'resource') {
        // Kurzer Präfix: Platzierungen und Planung hängen ebenfalls an der Bibliothek
        void qc.invalidateQueries({ queryKey: ['p', projectId] })
        return
      }
      void qc.invalidateQueries({ queryKey: qk.sources(projectId) })
      void qc.invalidateQueries({ queryKey: qk.uploads(projectId) })
      void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
      void qc.invalidateQueries({ queryKey: qk.jobs(projectId) })
    })
  }, [projectId, purpose, qc])
  const items = useSyncExternalStore(
    (cb) => manager.subscribe(() => cb()),
    () => manager.getItems(),
    () => manager.getItems(),
  )
  useEffect(() => {
    const busy = items.some((i) => ['pending', 'creating', 'uploading', 'completing'].includes(i.state))
    if (!busy) return
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault()
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [items])
  return { manager, items }
}
