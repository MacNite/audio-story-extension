import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { computeOffsets, visibleRange, windowItems, type WindowItem } from '../lib/windowing'

/** Puffer ober- und unterhalb des sichtbaren Bereichs (px) – genug für Tab-Navigation und schnelles Scrollen. */
const OVERSCAN_PX = 900
/** Erst nach so viel Scrollweg wird das Fenster neu berechnet (muss deutlich kleiner als der Puffer sein). */
const VIEW_STEP_PX = 150

interface View {
  start: number
  end: number
}

export interface WindowedList {
  /** Zu rendernde Einträge in Reihenfolge */
  items: WindowItem[]
  /** Wird gefenstert gerendert? (sonst alle Zeilen, keine Platzhalter) */
  virtual: boolean
}

/** Nächster scrollbarer Vorfahr; `null` = das Fenster selbst. */
function scrollParent(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
    const oy = getComputedStyle(p).overflowY
    if (oy === 'auto' || oy === 'scroll' || oy === 'overlay') return p
  }
  return null
}

/** Sichtbarer Ausschnitt in Koordinaten relativ zur Oberkante der Liste. */
function viewportOf(list: HTMLElement, scroller: HTMLElement | null): View {
  const rect = list.getBoundingClientRect()
  let top = 0
  let bottom = window.innerHeight || document.documentElement.clientHeight
  if (scroller) {
    const r = scroller.getBoundingClientRect()
    top = Math.max(top, r.top)
    bottom = Math.min(bottom, r.bottom)
  }
  return { start: top - rect.top, end: bottom - rect.top }
}

/**
 * Fensterliste mit unterschiedlich hohen Zeilen: rendert nur Zeilen im sichtbaren Bereich plus Puffer und
 * ersetzt den Rest durch Platzhalter. Gerenderte Zeilen werden per ResizeObserver gemessen (Attribut
 * `rowKeyAttribute` trägt den Schlüssel), ungemessene geschätzt. Angeheftete Schlüssel (fokussierte,
 * bearbeitete, aktive Zeile) bleiben immer eingehängt – so gehen Fokus und ungespeicherte Eingaben nie
 * verloren, und `scrollIntoView` findet die Zeile an ihrer berechneten Stelle.
 */
export function useWindowedList<E extends HTMLElement>({
  listRef,
  keys,
  enabled,
  estimate,
  pinned,
  rowKeyAttribute,
}: {
  /** Listenelement (direkte Kinder sind Zeilen und Platzhalter) */
  listRef: RefObject<E | null>
  keys: readonly string[]
  enabled: boolean
  /** Geschätzte Höhe (px) einer noch nicht gemessenen Zeile bei gegebener Listenbreite */
  estimate: (index: number, width: number) => number
  pinned: readonly (string | null | undefined)[]
  rowKeyAttribute: string
}): WindowedList {
  const [heights, setHeights] = useState<ReadonlyMap<string, number>>(() => new Map())
  const [layout, setLayout] = useState({ width: 0, gap: 4 })
  const [view, setView] = useState<View>(() => ({ start: 0, end: typeof window === 'undefined' ? 1000 : window.innerHeight }))

  const offsets = useMemo(
    () => (enabled ? computeOffsets(keys.length, (i) => heights.get(keys[i]) ?? estimate(i, layout.width), layout.gap) : null),
    [enabled, keys, heights, estimate, layout],
  )
  const indexOf = useMemo(() => (enabled ? new Map(keys.map((k, i) => [k, i])) : null), [enabled, keys])
  const pinnedKey = pinned.filter(Boolean).join('\n')

  const items = useMemo<WindowItem[]>(() => {
    if (!offsets || !indexOf) return keys.map((_, index) => ({ kind: 'row', index }))
    const range = visibleRange(offsets, view.start - OVERSCAN_PX, view.end + OVERSCAN_PX)
    const pins = pinnedKey ? pinnedKey.split('\n').map((k) => indexOf.get(k) ?? -1) : []
    return windowItems(offsets, range, pins, layout.gap)
  }, [offsets, indexOf, keys, view, pinnedKey, layout.gap])

  // Sichtbaren Bereich verfolgen (Scrollen in beliebigen Containern, Größenänderungen)
  useEffect(() => {
    const list = listRef.current
    if (!enabled || !list) return
    const scroller = scrollParent(list)
    let frame = 0
    const update = () => {
      frame = 0
      const v = viewportOf(list, scroller)
      setView((prev) =>
        Math.abs(prev.start - v.start) < VIEW_STEP_PX && Math.abs(prev.end - v.end) < VIEW_STEP_PX ? prev : v,
      )
    }
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(update)
    }
    schedule()
    window.addEventListener('scroll', schedule, { capture: true, passive: true })
    window.addEventListener('resize', schedule, { passive: true })
    return () => {
      window.removeEventListener('scroll', schedule, { capture: true })
      window.removeEventListener('resize', schedule)
      if (frame) cancelAnimationFrame(frame)
    }
  }, [enabled, listRef])

  // Zeilen und Listenbreite messen
  const observer = useRef<ResizeObserver | null>(null)
  const observed = useRef(new Set<Element>())
  const lastWidth = useRef(-1)
  useLayoutEffect(() => {
    const list = listRef.current
    if (!enabled || !list || typeof ResizeObserver === 'undefined') return
    const seen = observed.current
    const ro = new ResizeObserver((entries) => {
      let widthChanged = false
      const measured: [string, number][] = []
      for (const entry of entries) {
        const el = entry.target as HTMLElement
        if (el === list) {
          const width = entry.contentRect.width
          if (Math.abs(width - lastWidth.current) > 1) {
            widthChanged = lastWidth.current >= 0
            lastWidth.current = width
            const gap = parseFloat(getComputedStyle(list).rowGap) || 4
            setLayout((prev) => (prev.width === width && prev.gap === gap ? prev : { width, gap }))
          }
          continue
        }
        const key = el.getAttribute(rowKeyAttribute)
        const h = entry.borderBoxSize?.[0]?.blockSize ?? el.getBoundingClientRect().height
        if (key && h > 0) measured.push([key, h])
      }
      // Nach einer Breitenänderung stimmen alte Höhen nicht mehr: verwerfen, sichtbare Zeilen sind frisch gemessen
      if (!widthChanged && !measured.length) return
      setHeights((prev) => {
        let next: Map<string, number> | null = widthChanged ? new Map() : null
        for (const [key, h] of measured) {
          if (!widthChanged && Math.abs((prev.get(key) ?? -1) - h) < 0.5) continue
          next ??= new Map(prev)
          next.set(key, h)
        }
        return next ?? prev
      })
    })
    ro.observe(list)
    observer.current = ro
    return () => {
      ro.disconnect()
      observer.current = null
      seen.clear()
      lastWidth.current = -1
    }
  }, [enabled, listRef, rowKeyAttribute])

  // Nach jedem Rendern: neue Zeilen beobachten, ausgehängte freigeben
  useLayoutEffect(() => {
    const ro = observer.current
    const list = listRef.current
    if (!ro || !list) return
    const seen = observed.current
    const current = new Set<Element>(list.querySelectorAll(`:scope > [${rowKeyAttribute}]`))
    for (const el of seen) {
      if (!current.has(el)) {
        ro.unobserve(el)
        seen.delete(el)
      }
    }
    for (const el of current) {
      if (!seen.has(el)) {
        ro.observe(el)
        seen.add(el)
      }
    }
  })

  return { items, virtual: enabled }
}
