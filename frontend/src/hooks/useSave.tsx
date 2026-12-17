import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import { errorMessage } from '../api/client'

export type SaveState = 'idle' | 'saving' | 'saved' | 'error'

interface SaveCtx {
  state: SaveState
  error: { message: string; hint: string | null } | null
  lastSavedAt: number | null
  /** Führt eine Speicheroperation aus; Fehler werden gemerkt und können wiederholt werden. */
  run: <T>(key: string, fn: () => Promise<T>) => Promise<T | undefined>
  retryAll: () => void
}

interface Failed {
  fn: () => Promise<unknown>
  error: { message: string; hint: string | null }
}

const Ctx = createContext<SaveCtx | null>(null)

export function SaveProvider({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState(0)
  const [failed, setFailed] = useState<Record<string, Failed>>({})
  const [lastSavedAt, setLastSavedAt] = useState<number | null>(null)

  const run = useCallback(async <T,>(key: string, fn: () => Promise<T>): Promise<T | undefined> => {
    setPending((n) => n + 1)
    setFailed((f) => {
      if (!(key in f)) return f
      const next = { ...f }
      delete next[key]
      return next
    })
    try {
      const res = await fn()
      setLastSavedAt(Date.now())
      return res
    } catch (err) {
      const e = errorMessage(err)
      setFailed((f) => ({ ...f, [key]: { fn: fn as () => Promise<unknown>, error: e } }))
      return undefined
    } finally {
      setPending((n) => Math.max(0, n - 1))
    }
  }, [])

  const retryAll = useCallback(() => {
    for (const [key, f] of Object.entries(failed)) void run(key, f.fn)
  }, [failed, run])

  const failedList = Object.values(failed)
  const state: SaveState = pending > 0 ? 'saving' : failedList.length > 0 ? 'error' : lastSavedAt ? 'saved' : 'idle'
  const firstError = failedList[0]?.error ?? null
  const value = useMemo(
    () => ({ state, error: firstError, lastSavedAt, run, retryAll }),
    [state, firstError, lastSavedAt, run, retryAll],
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

const fallback: SaveCtx = {
  state: 'idle',
  error: null,
  lastSavedAt: null,
  run: async (_key, fn) => fn(),
  retryAll: () => {},
}

export function useSave(): SaveCtx {
  return useContext(Ctx) ?? fallback
}
