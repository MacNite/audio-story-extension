import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useSyncExternalStore } from 'react'
import { qk } from '../api/keys'
import { UploadManager, type UploadItem } from '../lib/upload'
import { browserUploadTransport } from '../lib/uploadTransport'

/** Ein Manager je Projekt – Uploads laufen beim Wechsel zwischen Schritten weiter. */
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

export function getUploadManager(projectId: string): UploadManager {
  let m = registry.get(projectId)
  if (!m) {
    m = new UploadManager(projectId, browserUploadTransport, safeStorage(), {
      onSourceCreated: () => invalidators.get(projectId)?.(),
    })
    registry.set(projectId, m)
  }
  return m
}

export function useUploads(projectId: string): { manager: UploadManager; items: UploadItem[] } {
  const qc = useQueryClient()
  const manager = getUploadManager(projectId)
  useEffect(() => {
    invalidators.set(projectId, () => {
      void qc.invalidateQueries({ queryKey: qk.sources(projectId) })
      void qc.invalidateQueries({ queryKey: qk.uploads(projectId) })
      void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
      void qc.invalidateQueries({ queryKey: qk.jobs(projectId) })
    })
  }, [projectId, qc])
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
