import { useState } from 'react'

/**
 * Lokaler Bearbeitungszustand, der übernommen wird, sobald sich der Serverwert (per `key`) ändert –
 * ohne Effekt-Kaskade („adjusting state when a prop changes“).
 */
export function useSynced<T>(value: T, key: string = String(value)): [T, (v: T | ((prev: T) => T)) => void] {
  const [state, setState] = useState(value)
  const [seen, setSeen] = useState(key)
  if (seen !== key) {
    setSeen(key)
    setState(value)
  }
  return [state, setState]
}
