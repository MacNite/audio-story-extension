/**
 * Reine Rechenhilfen für Fensterlisten: Nur die sichtbaren Zeilen (plus Puffer) werden gerendert, der Rest
 * wird durch Platzhalter gleicher Höhe ersetzt. Zeilen dürfen unterschiedlich hoch sein – gemessene Höhen
 * ersetzen nach und nach die Schätzung. Alle Koordinaten sind Pixel relativ zur Oberkante der Liste.
 */

/** Halboffener Indexbereich [start, end). */
export interface Range {
  start: number
  end: number
}

export type WindowItem = { kind: 'row'; index: number } | { kind: 'spacer'; key: string; height: number }

/**
 * Oberkanten aller Zeilen. `offsets[i]` ist die Oberkante von Zeile i, `offsets[count]` die Summe aller
 * Zeilen samt je einem folgenden Abstand (`gap`).
 */
export function computeOffsets(count: number, heightOf: (index: number) => number, gap: number): Float64Array {
  const out = new Float64Array(Math.max(0, count) + 1)
  for (let i = 0; i < count; i++) out[i + 1] = out[i] + Math.max(0, heightOf(i)) + gap
  return out
}

/** Gesamthöhe der Liste (ohne Abstand nach der letzten Zeile). */
export function totalHeight(offsets: ArrayLike<number>, gap: number): number {
  const count = offsets.length - 1
  return count > 0 ? Math.max(0, offsets[count] - gap) : 0
}

/** Index der Zeile an Position y (auf die Liste begrenzt); -1 bei leerer Liste. */
export function indexAt(offsets: ArrayLike<number>, y: number): number {
  const count = offsets.length - 1
  if (count <= 0) return -1
  let lo = 0
  let hi = count - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (offsets[mid] <= y) lo = mid
    else hi = mid - 1
  }
  return lo
}

/**
 * Zeilen, die den Bereich [from, to] berühren. Liegt der Bereich ganz oberhalb oder unterhalb der Liste,
 * ist das Ergebnis leer.
 */
export function visibleRange(offsets: ArrayLike<number>, from: number, to: number): Range {
  const count = offsets.length - 1
  if (count <= 0 || to < from || to < 0 || from >= offsets[count]) return { start: 0, end: 0 }
  const start = indexAt(offsets, Math.max(0, from))
  const end = Math.min(count, indexAt(offsets, to) + 1)
  return { start, end }
}

/**
 * Zu rendernde Einträge: alle Zeilen im Fenster, dazu angeheftete Zeilen außerhalb (z. B. fokussiert oder
 * in Bearbeitung – sie dürfen nie verschwinden). Lücken werden durch Platzhalter ersetzt, deren Höhe die
 * ausgelassenen Zeilen samt Abständen abdeckt. Zwischen allen Einträgen liegt weiterhin `gap`
 * (Flex-Abstand bzw. `space-y`).
 */
export function windowItems(
  offsets: ArrayLike<number>,
  range: Range,
  pinned: readonly number[],
  gap: number,
): WindowItem[] {
  const count = offsets.length - 1
  if (count <= 0) return []
  const wanted = new Set<number>()
  for (let i = Math.max(0, range.start); i < Math.min(count, range.end); i++) wanted.add(i)
  for (const p of pinned) if (Number.isInteger(p) && p >= 0 && p < count) wanted.add(p)
  const indices = [...wanted].sort((a, b) => a - b)

  const items: WindowItem[] = []
  const spacer = (from: number, to: number) =>
    items.push({ kind: 'spacer', key: `platz-${from}`, height: Math.max(0, offsets[to] - offsets[from] - gap) })
  let next = 0
  for (const i of indices) {
    if (i > next) spacer(next, i)
    items.push({ kind: 'row', index: i })
    next = i + 1
  }
  if (next < count) spacer(next, count)
  return items
}
