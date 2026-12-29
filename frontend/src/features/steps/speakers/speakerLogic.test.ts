import { describe, expect, it } from 'vitest'
import type { DiarizeDefault, DiarizePresetInfo, Speaker, TimelineSegment } from '../../../api/types'
import { defaultPreset, mergeTarget, parseExpected, rangeSelect, supportLabel, urgentCount, visibleRange } from './speakerLogic'

const preset = (key: DiarizePresetInfo['key'], installed: boolean): DiarizePresetInfo => ({ key, label: key, help: '', model: '', installed })
const speaker = (id: string, name: string, speech_seconds: number, verified = false) => ({ id, name, speech_seconds, verified }) as Speaker
const seg = (id: string, start: number, speaker_id: string | null = 'x', end = start + 4): TimelineSegment => ({
  id,
  start,
  end,
  speaker_id,
  text: '',
  manual: false,
  uncertain: false,
  overlap: false,
})

describe('parseExpected', () => {
  it('leer bedeutet keine Angabe', () => expect(parseExpected('  ')).toBe(0))
  it('nimmt ganze Zahlen im Bereich', () => {
    expect(parseExpected(' 7 ')).toBe(7)
    for (const raw of ['0', '-3', '51', '2.5', 'zehn']) expect(parseExpected(raw)).toBeNull()
  })
})

describe('defaultPreset', () => {
  const server = (preset: DiarizeDefault['preset'], installed = true): DiarizeDefault => ({ preset, model: 'M', installed })
  it('wählt nie eine nicht installierte Voreinstellung', () => {
    const p = [preset('fast', true), preset('balanced', false), preset('accurate', false)]
    expect(defaultPreset(null, server('fast'), p)).toBe('fast')
    expect(defaultPreset('accurate', server('fast'), p)).toBe('fast')
    expect(defaultPreset(null, server('fast', false), p.map((x) => ({ ...x, installed: false })))).toBeNull()
  })
  it('behält ohne Projektwert das Servermodell, auch wenn weitere Modelle installiert sind', () => {
    const p = [preset('fast', true), preset('balanced', true), preset('accurate', true)]
    expect(defaultPreset('accurate', server('fast'), p)).toBe('accurate')
    expect(defaultPreset(null, server('fast'), p)).toBe('fast')
    expect(defaultPreset(null, server(null), p)).toBeNull() // eigenes Modell ohne Stufe: nichts übermitteln
  })
  it('schlägt nur bei fehlendem Servermodell eine installierte Stufe vor', () => {
    const p = [preset('fast', false), preset('balanced', true), preset('accurate', true)]
    expect(defaultPreset(null, server('fast', false), p)).toBe('balanced')
  })
})

describe('mergeTarget', () => {
  it('behält den selbst vergebenen Namen, auch bei weniger Sprechzeit', () => {
    const [t] = mergeTarget(speaker('a', 'Sprecher 2', 900), speaker('b', 'Anna', 30))
    expect(t.id).toBe('b')
  })
  it('sonst gewinnt bestätigt, dann die Sprechzeit', () => {
    expect(mergeTarget(speaker('a', 'Anna', 900), speaker('b', 'Ben', 30, true))[0].id).toBe('b')
    expect(mergeTarget(speaker('a', 'Sprecher 1', 10), speaker('b', 'Sprecher 2', 30))[0].id).toBe('b')
  })
})

describe('Zeitleiste', () => {
  const segs = [seg('a', 0, 'x', 60), seg('b', 5, 'y'), seg('c', 10), seg('d', 20, 'y'), seg('e', 30), seg('f', 90)]
  it('zeigt auch lange Abschnitte, die vor dem Ausschnitt beginnen', () => {
    const [i, j] = visibleRange(segs, 25, 40)
    expect(segs.slice(i, j).map((s) => s.id)).toContain('a')
    expect(segs.slice(i, j).map((s) => s.id)).toContain('e')
    expect(segs.slice(i, j).map((s) => s.id)).not.toContain('f')
  })
  it('markiert Bereiche nur innerhalb einer Spur', () => {
    expect(rangeSelect(segs, 'a', 'e')).toEqual(['a', 'c', 'e'])
    expect(rangeSelect(segs, 'e', 'b')).toEqual(['b', 'd'])
    expect(rangeSelect(segs, 'weg', 'c')).toEqual(['c'])
  })
})

it('Belegstärke wird als Einstufung gezeigt', () => {
  expect([0.9, 0.55, 0.35, null].map((c) => supportLabel(c).label)).toEqual(['gut belegt', 'teilweise belegt', 'schwach belegt', 'schwach belegt'])
})

it('Startansicht zählt nur wirksame, noch offene Entscheidungen', () => {
  const item = (kind: 'mixed' | 'cross' | 'weak' | 'open', status?: 'later') => ({ id: kind, kind, speaker_ids: [], seconds: 1, reason: '', status })
  expect(urgentCount([item('mixed'), item('cross', 'later'), item('weak'), item('open')])).toBe(1)
})
