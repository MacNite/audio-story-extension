import { describe, expect, it } from 'vitest'
import { formatBytes, formatClock, formatDuration, formatEta, formatPrecise, parseClock, percent, plural } from './format'

describe('Formatierung', () => {
  it('formatClock zeigt m:ss bzw. h:mm:ss und fängt ungültige Werte ab', () => {
    expect(formatClock(0)).toBe('0:00')
    expect(formatClock(65.9)).toBe('1:05')
    expect(formatClock(3723)).toBe('1:02:03')
    expect(formatClock(-4)).toBe('0:00')
    expect(formatClock(Number.NaN)).toBe('0:00')
    expect(formatClock(null)).toBe('0:00')
  })

  it('formatPrecise ergänzt Zehntelsekunden mit Komma', () => {
    expect(formatPrecise(62.45)).toBe('1:02,4')
    expect(formatPrecise(undefined)).toBe('0:00,0')
  })

  it('formatDuration nutzt deutsche Einheiten', () => {
    expect(formatDuration(12)).toBe('12 Sek.')
    expect(formatDuration(252)).toBe('4 Min. 12 Sek.')
    expect(formatDuration(3900)).toBe('1 Std. 5 Min.')
    expect(formatDuration(null)).toBe('unbekannt')
  })

  it('formatBytes rechnet in SI-Einheiten mit Dezimalkomma', () => {
    expect(formatBytes(999)).toBe('999 B')
    expect(formatBytes(1_500_000)).toBe('1,5 MB')
    expect(formatBytes(null)).toBe('–')
  })

  it('plural enthält die Zahl genau einmal', () => {
    expect(plural(1, 'Quelle', 'Quellen')).toBe('1 Quelle')
    expect(plural(3, 'Quelle', 'Quellen')).toBe('3 Quellen')
    expect(plural(0, 'Quelle', 'Quellen')).toBe('0 Quellen')
    expect(plural(1200, 'Satz', 'Sätze')).toBe('1.200 Sätze')
  })

  it('percent begrenzt auf 0–100 und ist robust gegen 0', () => {
    expect(percent(5, 10)).toBe(50)
    expect(percent(20, 10)).toBe(100)
    expect(percent(5, 0)).toBe(0)
    expect(percent(undefined, 10)).toBe(0)
  })

  it('formatEta zeigt nur vom Server gelieferte Restzeiten', () => {
    expect(formatEta(null)).toBeNull()
    expect(formatEta(-1)).toBeNull()
    expect(formatEta(0.2)).toBe('noch ca. 1 Sek.')
    expect(formatEta(125)).toBe('noch ca. 2 Min. 5 Sek.')
  })

  it('parseClock liest Komma, Punkt und Doppelpunkt-Angaben', () => {
    expect(parseClock('83,5')).toBe(83.5)
    expect(parseClock('1:23.5')).toBe(83.5)
    expect(parseClock('1:02:03')).toBe(3723)
    expect(parseClock('')).toBeNull()
    expect(parseClock('1::2')).toBeNull()
    expect(parseClock('abc')).toBeNull()
  })
})
