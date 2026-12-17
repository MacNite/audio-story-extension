import { describe, expect, it } from 'vitest'
import { computeOffsets, indexAt, totalHeight, visibleRange, windowItems, type WindowItem } from './windowing'

const heights = [50, 100, 30, 70, 50]
const GAP = 4
const offsets = computeOffsets(heights.length, (i) => heights[i], GAP)

/** Summe der Höhen aller Einträge plus Abstände dazwischen – muss der vollen Liste entsprechen. */
function renderedHeight(items: WindowItem[], h: number[]): number {
  const sum = items.reduce((n, it) => n + (it.kind === 'row' ? h[it.index] : it.height), 0)
  return sum + Math.max(0, items.length - 1) * GAP
}

describe('computeOffsets', () => {
  it('summiert Höhen und Abstände', () => {
    expect([...offsets]).toEqual([0, 54, 158, 192, 266, 320])
    expect(totalHeight(offsets, GAP)).toBe(316)
  })

  it('nutzt Schätzungen für ungemessene Zeilen und behandelt leere Listen', () => {
    const measured = new Map([[1, 120]])
    const off = computeOffsets(3, (i) => measured.get(i) ?? 60, 0)
    expect([...off]).toEqual([0, 60, 180, 240])
    expect([...computeOffsets(0, () => 10, GAP)]).toEqual([0])
    expect(totalHeight(computeOffsets(0, () => 10, GAP), GAP)).toBe(0)
  })
})

describe('indexAt', () => {
  it('findet die Zeile zu einer Position', () => {
    expect(indexAt(offsets, -10)).toBe(0)
    expect(indexAt(offsets, 0)).toBe(0)
    expect(indexAt(offsets, 53)).toBe(0)
    expect(indexAt(offsets, 54)).toBe(1)
    expect(indexAt(offsets, 191)).toBe(2)
    expect(indexAt(offsets, 10_000)).toBe(4)
    expect(indexAt(computeOffsets(0, () => 1, 0), 5)).toBe(-1)
  })
})

describe('visibleRange', () => {
  it('liefert alle Zeilen, die den Bereich berühren', () => {
    expect(visibleRange(offsets, 60, 170)).toEqual({ start: 1, end: 3 })
    expect(visibleRange(offsets, 0, 10_000)).toEqual({ start: 0, end: 5 })
    expect(visibleRange(offsets, -500, 10)).toEqual({ start: 0, end: 1 })
  })

  it('ist leer, wenn der Bereich außerhalb der Liste liegt', () => {
    expect(visibleRange(offsets, -500, -1)).toEqual({ start: 0, end: 0 })
    expect(visibleRange(offsets, 400, 900)).toEqual({ start: 0, end: 0 })
    expect(visibleRange(computeOffsets(0, () => 1, 0), 0, 100)).toEqual({ start: 0, end: 0 })
  })

  it('bleibt bei 10 000 Zeilen klein', () => {
    const big = computeOffsets(10_000, () => 80, GAP)
    const r = visibleRange(big, 420_000 - 800, 420_000 + 900 + 800)
    expect(r.end - r.start).toBeLessThan(40)
    expect(r.start).toBe(indexAt(big, 420_000 - 800))
  })
})

describe('windowItems', () => {
  it('ersetzt ausgelassene Zeilen durch Platzhalter gleicher Höhe', () => {
    const items = windowItems(offsets, { start: 2, end: 4 }, [], GAP)
    expect(items).toEqual([
      { kind: 'spacer', key: 'platz-0', height: 154 },
      { kind: 'row', index: 2 },
      { kind: 'row', index: 3 },
      { kind: 'spacer', key: 'platz-4', height: 50 },
    ])
    expect(renderedHeight(items, heights)).toBe(totalHeight(offsets, GAP))
  })

  it('rendert angeheftete Zeilen außerhalb des Fensters an der berechneten Stelle', () => {
    const items = windowItems(offsets, { start: 0, end: 1 }, [3], GAP)
    expect(items.map((i) => (i.kind === 'row' ? i.index : i.key))).toEqual([0, 'platz-1', 3, 'platz-4'])
    expect(renderedHeight(items, heights)).toBe(totalHeight(offsets, GAP))
    // Oberkante der angehefteten Zeile = berechneter Versatz
    const spacer = items[1] as Extract<WindowItem, { kind: 'spacer' }>
    expect(heights[0] + GAP + spacer.height + GAP).toBe(offsets[3])
  })

  it('ignoriert doppelte und ungültige Anheftungen', () => {
    const items = windowItems(offsets, { start: 1, end: 3 }, [1, 2, -1, 99, Number.NaN], GAP)
    expect(items.filter((i) => i.kind === 'row').map((i) => (i as { index: number }).index)).toEqual([1, 2])
  })

  it('besteht bei leerem Fenster nur aus einem Platzhalter (plus Anheftungen)', () => {
    expect(windowItems(offsets, { start: 0, end: 0 }, [], GAP)).toEqual([
      { kind: 'spacer', key: 'platz-0', height: totalHeight(offsets, GAP) },
    ])
    const items = windowItems(offsets, { start: 0, end: 0 }, [4], GAP)
    expect(items).toEqual([
      { kind: 'spacer', key: 'platz-0', height: offsets[4] - GAP },
      { kind: 'row', index: 4 },
    ])
    expect(windowItems(computeOffsets(0, () => 1, GAP), { start: 0, end: 5 }, [0], GAP)).toEqual([])
  })
})
