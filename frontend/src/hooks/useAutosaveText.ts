import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { SaveError } from '../lib/saveCoordinator'
import { useSaveActions, useSaveError } from './useSave'

export interface AutosaveText {
  text: string
  /** Lokale Eingabe, die noch nicht bestätigt gespeichert ist (wartend, laufend oder fehlgeschlagen) */
  dirty: boolean
  /** Offener Speicherfehler dieses Feldes – bleibt sichtbar, bis ein neuer Versuch gelingt */
  error: SaveError | null
  onChange: (value: string) => void
  onBlur: () => void
  /** Speichert die aktuelle Eingabe sofort (auch als „Erneut speichern“) */
  commit: () => Promise<boolean>
}

/**
 * Textfeld mit verzögertem Speichern und Speichern beim Verlassen.
 *
 * * Wartende Eingaben gehen nie verloren: beim Aushängen (Kapitel-/Fassungswechsel) und bei `flushAll`
 *   (z. B. vor der Freigabe) werden sie sofort gespeichert.
 * * Ein neuer Serverwert wird nur übernommen, wenn es keine ungespeicherte lokale Eingabe gibt – eine
 *   langsame, ältere Antwort überschreibt also nie neuere Eingaben.
 * * `save` muss den Speichervorgang über `run(id, …)` des SaveProviders ausführen, damit Fehler diesem
 *   Feld zugeordnet werden, und bei Erfolg `true` liefern.
 */
export function useAutosaveText({
  id,
  value,
  save,
  delay = 1200,
}: {
  id: string
  value: string
  save: (value: string) => Promise<boolean>
  delay?: number
}): AutosaveText {
  const actions = useSaveActions()
  const error = useSaveError(id)
  const [text, setText] = useState(value)
  const [server, setServer] = useState(value)
  const [dirty, setDirty] = useState(false)
  if (server !== value) {
    setServer(value)
    if (!dirty) setText(value)
    else if (value === text) setDirty(false)
  }

  const latest = useRef(value) // aktuelle lokale Eingabe
  const confirmed = useRef(value) // Stand, den der Server sicher hat
  const inflight = useRef<string | null>(null) // Wert der neuesten noch laufenden Anfrage
  const requestNo = useRef(0)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const saveRef = useRef(save)

  useLayoutEffect(() => {
    saveRef.current = save
  })
  useLayoutEffect(() => {
    latest.current = text
  }, [text])
  useLayoutEffect(() => {
    confirmed.current = value
  }, [value])

  const commit = useCallback((): Promise<boolean> => {
    if (timer.current) {
      clearTimeout(timer.current)
      timer.current = null
    }
    actions.setQueued(id, false)
    const v = latest.current
    if (v === (inflight.current ?? confirmed.current)) {
      if (inflight.current === null) {
        // Zurück auf dem gespeicherten Stand: nichts zu tun, ein alter Fehler ist erledigt
        setDirty(false)
        actions.dismiss(id)
      }
      return Promise.resolve(true)
    }
    const no = ++requestNo.current
    inflight.current = v
    return saveRef.current(v).then((ok) => {
      if (requestNo.current === no) {
        inflight.current = null
        if (ok) confirmed.current = v
      }
      if (ok && latest.current === v) setDirty(false)
      return ok
    })
  }, [actions, id])

  const commitRef = useRef(commit)
  useLayoutEffect(() => {
    commitRef.current = commit
  })

  // Vor einer Freigabe o. Ä.: wartende Eingabe sofort speichern
  useEffect(
    () => actions.register(id, () => (timer.current ? commitRef.current() : undefined)),
    [actions, id],
  )
  // Beim Aushängen nichts verwerfen
  useEffect(
    () => () => {
      if (timer.current) void commitRef.current()
    },
    [],
  )

  const onChange = useCallback(
    (v: string) => {
      setText(v)
      latest.current = v
      setDirty(true)
      if (timer.current) clearTimeout(timer.current)
      actions.setQueued(id, true)
      timer.current = setTimeout(() => {
        timer.current = null
        void commitRef.current()
      }, delay)
    },
    [actions, id, delay],
  )
  const onBlur = useCallback(() => void commitRef.current(), [])

  return { text, dirty, error, onChange, onBlur, commit }
}
