import { createContext, useCallback, useContext, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'
import { SaveCoordinator, type SaveActions, type SaveError, type SaveSnapshot } from '../lib/saveCoordinator'

export type { SaveActions, SaveError, SaveSnapshot, SaveState } from '../lib/saveCoordinator'

export type SaveCtx = SaveSnapshot & SaveActions

const Ctx = createContext<SaveCoordinator | null>(null)

/** Gemeinsamer Speicherzustand eines Projekts (Statusanzeige, Fehler, Flush vor Freigaben). */
export function SaveProvider({ children }: { children: ReactNode }) {
  const [coordinator] = useState(() => new SaveCoordinator())
  return <Ctx.Provider value={coordinator}>{children}</Ctx.Provider>
}

// Außerhalb eines Projekts (z. B. in Tests einzelner Komponenten)
const fallback = new SaveCoordinator()

function useCoordinator(): SaveCoordinator {
  return useContext(Ctx) ?? fallback
}

/** Speicherzustand und Aktionen; rendert bei jeder Zustandsänderung neu. */
export function useSave(): SaveCtx {
  const c = useCoordinator()
  const snap = useSyncExternalStore(c.subscribe, c.getSnapshot, c.getSnapshot)
  return useMemo(
    () => ({
      ...snap,
      run: c.run,
      retryAll: c.retryAll,
      retryWhere: c.retryWhere,
      dismiss: c.dismiss,
      dismissWhere: c.dismissWhere,
      register: c.register,
      setQueued: c.setQueued,
      flushAll: c.flushAll,
    }),
    [snap, c],
  )
}

/** Nur die (stabilen) Aktionen – für Komponenten, die nicht bei jedem Speicherzustand neu rendern sollen. */
export function useSaveActions(): SaveActions {
  return useCoordinator()
}

/** Offener Speicherfehler für genau einen Schlüssel (rendert nur neu, wenn er sich ändert). */
export function useSaveError(key: string): SaveError | null {
  const c = useCoordinator()
  const get = useCallback(() => c.getSnapshot().errors[key] ?? null, [c, key])
  return useSyncExternalStore(c.subscribe, get, get)
}

/** Erster offener Speicherfehler, dessen Schlüssel zu `match` passt (stabile Referenz). */
export function useSaveErrorWhere(match: (key: string) => boolean): SaveError | null {
  const c = useCoordinator()
  const get = useCallback(() => {
    const errors = c.getSnapshot().errors
    for (const key in errors) if (match(key)) return errors[key]
    return null
  }, [c, match])
  return useSyncExternalStore(c.subscribe, get, get)
}
