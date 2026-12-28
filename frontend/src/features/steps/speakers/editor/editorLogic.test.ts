import { describe, expect, it } from 'vitest'
import type { Role, Speaker, TimedWord, TimelineSegment } from '../../../../api/types'
import { buildChanges, EMPTY_FORM } from './assignForm'
import {
  anchoredScroll,
  applyResult,
  between,
  buildCast,
  codePoints,
  columnPeaks,
  cutSegments,
  findFrom,
  formatTimecode,
  isOpen,
  isTarget,
  matches,
  maxZoom,
  partText,
  peakWindow,
  playRangesOf,
  quickChoices,
  resolveSegments,
  resolveWords,
  roleOf,
  snapText,
  statusText,
  thin,
} from './editorLogic'

const seg = (id: string, start: number, end: number, x: Partial<TimelineSegment> = {}) =>
  ({ id, start, end, text: `Text ${id}`, speaker_id: null, role_id: null, role_manual: false, manual: false, uncertain: false, overlap: false, word_times: true, ...x }) as TimelineSegment
const sp = (id: string, name: string) => ({ id, name, color: '#111111' }) as unknown as Speaker
const role = (id: string, name: string, speaker_ids: string[], confirmed = true) => ({ id, name, speaker_ids, confirmed, color: '#222222', kind: 'character' }) as unknown as Role

const speakers = [sp('a', 'Anna'), sp('b', 'Bernd'), sp('c', 'Carla')]
const cast = buildCast(speakers, [role('r1', 'Erzähler', ['a']), role('r2', 'Lena', ['a']), role('r3', 'Bernd', ['b'])])

describe('Zeit und Zoom', () => {
  it('schreibt HH:MM:SS.mmm ohne Rundungssprünge', () => {
    expect(formatTimecode(3725.0456)).toBe('01:02:05.046')
    expect(formatTimecode(59.9996)).toBe('00:01:00.000')
    expect(formatTimecode(-1)).toBe('00:00:00.000')
  })

  it('hält die Ankerzeit beim Zoomen an derselben Stelle', () => {
    expect(anchoredScroll(100, 300, 10) + 300).toBe(100 * 10)
    expect(anchoredScroll(1, 300, 10)).toBe(0)
  })

  it('begrenzt den Zoom auch bei sehr langen Dateien auf darstellbare Breiten', () => {
    const z = maxZoom(12 * 3600, 800)
    expect(z * 800).toBeLessThanOrEqual(2 * 15_000_000)
    expect(maxZoom(60, 800)).toBeGreaterThanOrEqual(16)
  })

  it('verschiebt Wellenform-Ausschnitte nicht gegenüber der Zeitachse', () => {
    const peaks = Array.from({ length: 100 }, (_, i) => (i === 50 ? 1 : 0)) // 10 s, Ausschlag bei 5,0–5,1 s
    const c = columnPeaks(peaks, 0, 10, 4, 10, 20)
    expect([...c].findIndex((v) => v > 0)).toBe(10)
    const w = peakWindow(100, 130, 1000)!
    expect(w[0]).toBeLessThanOrEqual(100)
    expect(w[1]).toBeGreaterThanOrEqual(130)
    expect(peakWindow(0, 1000, 5000)).toBeNull()
  })
})

describe('Gesamtansicht langer Folgen', () => {
  const many = Array.from({ length: 9000 }, (_, i) => seg(String(i), i * 2.4, i * 2.4 + 2.2, { speaker_id: i === 4000 ? null : 'b' }))

  it('zeichnet höchstens einen Block je Spalte, offene und ausgewählte bleiben sichtbar', () => {
    const out = thin(many, 1000 / 21600, (s) => s.id === '7001', (s) => isOpen(s, cast))
    expect(out.length).toBeLessThan(350)
    expect(out.some((s) => s.id === '4000')).toBe(true)
    expect(out.some((s) => s.id === '7001')).toBe(true)
    expect(out.map((s) => s.start)).toEqual([...out.map((s) => s.start)].sort((a, b) => a - b))
  })

  it('lässt bei lesbarem Maßstab nichts weg', () => {
    expect(thin(many.slice(0, 500), 20, () => false, () => false)).toHaveLength(500)
  })
})

describe('Wirksame Rolle', () => {
  it('leitet nur eindeutige Rollen ab', () => {
    expect(roleOf(seg('1', 0, 1, { speaker_id: 'b' }), cast)?.id).toBe('r3')
    expect(roleOf(seg('1', 0, 1, { speaker_id: 'a' }), cast)).toBeNull()
    expect(roleOf(seg('1', 0, 1, { speaker_id: 'a', role_id: 'r2' }), cast)?.id).toBe('r2')
    // Bewusst leer bleibt leer
    expect(roleOf(seg('1', 0, 1, { speaker_id: 'b', role_manual: true }), cast)).toBeNull()
  })

  it('zieht bestätigte Rollen vorgeschlagenen vor', () => {
    const c = buildCast(speakers, [role('x', 'Alt', ['a']), role('y', 'Vorschlag', ['a'], false)])
    expect(roleOf(seg('1', 0, 1, { speaker_id: 'a' }), c)?.id).toBe('x')
  })

  it('unterscheidet offen, automatisch und von Hand', () => {
    expect(isOpen(seg('1', 0, 1, { speaker_id: 'a' }), cast)).toBe(true)
    expect(isOpen(seg('1', 0, 1, { speaker_id: 'b' }), cast)).toBe(false)
    expect(matches(seg('1', 0, 1, { speaker_id: 'b' }), 'auto', cast)).toBe(true)
    expect(matches(seg('1', 0, 1, { speaker_id: 'b', manual: true }), 'auto', cast)).toBe(false)
    expect(isTarget(seg('1', 0, 1, { speaker_id: 'b', uncertain: true }), 'unsure', cast)).toBe(true)
    expect(statusText(seg('1', 0, 1, { speaker_id: 'b', manual: true }), cast)).toBe('Bernd, Bernd (von Hand)')
    expect(statusText(seg('1', 0, 1), cast)).toBe('kein Sprecher, keine Rolle')
  })
})

describe('Bereich → Abschnitte und Wörter', () => {
  const segs = [seg('1', 0, 10), seg('2', 10, 20), seg('3', 25, 30)]
  const words = (...w: [string, number, number, number, number][]): TimedWord[] => w
  const two = words(['Guten', 10, 12, 0, 5], ['Tag', 12, 14, 6, 9], ['sagte', 15, 17, 10, 15], ['er', 17, 20, 16, 18])

  it('rastet auf überwiegend enthaltene Abschnitte ein', () => {
    expect(resolveSegments(segs, 4, 14)).toMatchObject({ segmentIds: ['1'], start: 0, end: 10 })
    expect(resolveSegments(segs, 4, 16).segmentIds).toEqual(['1', '2'])
    // Kleiner Bereich mitten in einem langen Abschnitt wählt diesen
    expect(resolveSegments(segs, 12, 13).segmentIds).toEqual(['2'])
  })

  it('erfindet in Pausen keine Abschnitte', () => {
    expect(resolveSegments(segs, 21, 24)).toEqual({ start: 21, end: 24, segmentIds: [], parts: [], pending: [] })
    expect(resolveWords(segs, 21, 24, {})).toEqual({ start: 21, end: 24, segmentIds: [], parts: [], pending: [] })
  })

  it('teilt an Wortgrenzen und lässt ganze Abschnitte ganz', () => {
    expect(cutSegments(segs, 0, 14).map((s) => s.id)).toEqual(['2'])
    const r = resolveWords(segs, 0, 14.2, { '2': two })
    expect(r).toEqual({ start: 0, end: 14, segmentIds: ['1'], parts: [{ segment_id: '2', to_char: 9 }], pending: [] })
    expect(resolveWords(segs, 12.1, 17.2, { '2': two }).parts).toEqual([{ segment_id: '2', from_char: 6, to_char: 15 }])
  })

  it('verlangt ohne Wortzeiten eine Bestätigung, statt zu raten', () => {
    const r = resolveWords(segs, 13, 30, {})
    expect(r.segmentIds).toEqual(['3'])
    expect(r.parts).toEqual([])
    expect(r.pending).toEqual([{ id: '2', from: 13 }])
  })
})

describe('Textstellen', () => {
  it('erweitert auf ganze Wörter und zählt Codepunkte wie der Server', () => {
    const t = '😀 Guten Tag, Lena'
    const [a, b] = snapText(t, t.indexOf('ut'), t.indexOf('ag'))!
    expect(t.slice(a, b)).toBe('Guten Tag,')
    expect(codePoints(t.slice(0, a))).toBe(2)
    expect(partText(t, { from_char: 2, to_char: 12 })).toBe('Guten Tag,')
    expect(snapText('ab cd', 2, 3)).toBeNull()
  })
})

describe('Mehrfachauswahl', () => {
  const segs = [seg('1', 0, 1), seg('2', 1, 2), seg('3', 2, 3), seg('4', 3, 4)]

  it('hört nur Markiertes, benachbarte Abschnitte am Stück', () => {
    expect(playRangesOf(segs, new Set(['1', '2', '4']))).toEqual([
      [0, 2],
      [3, 4],
    ])
    expect(between(segs, '3', '1')).toEqual(['1', '2', '3'])
    expect(between(segs, null, '2')).toEqual(['2'])
  })

  it('findet die nächste Stelle nur in Suchrichtung', () => {
    expect(findFrom(segs, 1, 1, (s) => s.id === '4')).toBe(3)
    expect(findFrom(segs, 1, 1, (s) => s.id === '1')).toBe(-1)
    expect(findFrom(segs, 1, -1, (s) => s.id === '1')).toBe(0)
  })

  it('übernimmt Serverantworten samt neuer Teilabschnitte in Reihenfolge', () => {
    const d = applyResult({ source_id: 'q', duration: 4, segments: segs, revision: 'alt' } as never, {
      revision: 'neu',
      segments: [seg('2', 1, 1.5, { speaker_id: 'a' }), seg('5', 1.5, 2)],
    })
    expect(d.segments.map((s) => s.id)).toEqual(['1', '2', '5', '3', '4'])
    expect(d.segments[1].speaker_id).toBe('a')
    expect(d.revision).toBe('neu')
  })
})

describe('Eingaben → Änderung', () => {
  it('1:1 legt Sprecher und Rolle gemeinsam an', () => {
    expect(buildChanges({ ...EMPTY_FORM, speaker: 'new', speakerName: ' Mia ' }, 'one_to_one', cast)).toMatchObject({
      speaker: { action: 'create', name: 'Mia' },
      role: { action: 'create', name: 'Mia', kind: 'character' },
      link: true,
      problem: null,
    })
    expect(buildChanges({ ...EMPTY_FORM, speaker: 'new' }, 'one_to_one', cast).problem).toBeTruthy()
    expect(buildChanges({ ...EMPTY_FORM, speaker: 'b' }, 'one_to_one', cast)).toMatchObject({ speaker: { id: 'b' }, role: { action: 'keep' }, problem: null })
    expect(buildChanges({ ...EMPTY_FORM, speaker: 'r:r3' }, 'one_to_one', cast).problem).toBeTruthy()
  })

  it('getrennt bleibt die andere Dimension unangetastet', () => {
    expect(buildChanges({ ...EMPTY_FORM, speaker: 'a' }, 'separate', cast)).toEqual({ speaker: { action: 'assign', id: 'a' }, role: { action: 'keep' }, link: false, problem: null })
    expect(buildChanges({ ...EMPTY_FORM, role: 'clear' }, 'separate', cast)).toMatchObject({ speaker: { action: 'keep' }, role: { action: 'clear' } })
    expect(buildChanges(EMPTY_FORM, 'separate', cast).problem).toBeTruthy()
    // Bestehendes Paar ohne Verknüpfung: nicht still verbinden, der Server fragt nach
    expect(buildChanges({ ...EMPTY_FORM, speaker: 'b', role: 'r1' }, 'separate', cast).link).toBe(false)
  })

  it('bietet je verknüpfter Rolle eine Schnellwahl an', () => {
    expect(quickChoices(speakers, cast, 'separate').map((q) => q.label)).toEqual(['Anna / Erzähler', 'Anna / Lena', 'Bernd', 'Carla'])
  })
})
