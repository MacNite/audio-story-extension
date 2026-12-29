import { describe, expect, it } from 'vitest'
import type { AudioResource, Cue, CueOverview, CueResult, InsertEntry, LayerState } from '../../../api/resources'
import { describeResources } from '../production/productionLogic'
import {
  addCues,
  anchorKeys,
  chapterMarkers,
  effectiveCues,
  effectiveRule,
  hasOverrides,
  moveAtAnchor,
  newCueId,
  patchCue,
  removeCue,
  withRule,
} from './cueLogic'

const layer = (extra: Partial<LayerState> = {}): LayerState => ({ revision: 0, rules: {}, order: {}, skip_all: false, cues: [], ...extra })
const empty: CueResult = { uses: [], problems: [], sequence: [], total_seconds: 0, count: 0, added_seconds: 0, added_bytes: 0 }
const cue = (id: string, extra: Partial<Cue> = {}): Cue => ({
  id,
  resource_id: 'r1',
  base_cue_id: null,
  scope: 'chapter_start',
  target_sid: 'k1',
  enabled: true,
  ...extra,
})
const overview = (script: LayerState, production = layer()): CueOverview => ({
  version: { id: 'v', number: 1, status: 'draft', title: 'T' },
  structure: [],
  layers: { script, production },
  script: empty,
  production: empty,
  estimated: true,
})
const r = { id: 'r1', default_placement: 'chapter_start' } as AudioResource
const insert = (key: string, anchor: string, scope: InsertEntry['scope']): InsertEntry => ({
  kind: 'insert',
  key,
  anchor,
  scope,
  origin: 'default',
  resource_id: key,
  title: key,
  start: 0,
  duration: 1,
})

describe('Regeln und Vorrang', () => {
  it('Projektvorgabe < Skript < Produktion, je Angabe mit Herkunft', () => {
    expect(effectiveRule(overview(layer()), 'production', r)).toMatchObject({ placement: 'chapter_start', placementOrigin: 'default', excluded: false })
    const script = layer({ rules: { r1: { placement: 'between', skip: ['k2'] } } })
    const production = layer({ rules: { r1: { placement: 'book_start' } } })
    const data = overview(script, production)
    expect(effectiveRule(data, 'script', r)).toMatchObject({ placement: 'between', placementOrigin: 'script' })
    expect(effectiveRule(data, 'production', r)).toMatchObject({ placement: 'book_start', placementOrigin: 'production', skip: ['k2'] })
  })

  it('eine Produktion kann den Ausschluss des Skripts aufheben', () => {
    const data = overview(layer({ rules: { r1: { excluded: true } } }), layer({ rules: { r1: { excluded: false } } }))
    expect(effectiveRule(data, 'script', r).excluded).toBe(true)
    expect(effectiveRule(data, 'production', r).excluded).toBe(false)
  })

  it('leere Regeln erben wieder', () => {
    const a = withRule(layer(), 'r1', { placement: 'manual' })
    expect(hasOverrides(a)).toBe(true)
    expect(withRule(a, 'r1', { placement: null }).rules).toEqual({})
  })
})

describe('Einzelplatzierungen', () => {
  it('Kennungen sind gültig und eindeutig', () => {
    expect(newCueId()).toMatch(/^[a-z0-9]{32}$/)
    const l = addCues(layer(), 'r1', 'chapter_start', ['k1', 'k2'])
    expect(l.cues.map((c) => c.target_sid)).toEqual(['k1', 'k2'])
    expect(new Set(l.cues.map((c) => c.id)).size).toBe(2)
  })

  it('Änderungen in der Produktion übersteuern, ohne das Skript zu verändern', () => {
    const script = layer({ cues: [cue('a')] })
    const [item] = effectiveCues(overview(script), 'production')
    expect(item).toMatchObject({ key: 'cue:a', origin: 'script' })
    const production = patchCue(layer(), 'production', item, { enabled: false })
    expect(production.cues).toHaveLength(1)
    expect(production.cues[0]).toMatchObject({ base_cue_id: 'a', enabled: false })
    // Ein zweiter, noch auf dem alten Stand ausgelöster Klick erzeugt keine doppelte Übersteuerung
    expect(patchCue(production, 'production', item, { enabled: true }).cues).toHaveLength(1)
    const [over] = effectiveCues(overview(script, production), 'production')
    expect(over).toMatchObject({ key: 'cue:a', origin: 'production', base: { id: 'a' } })
    expect(removeCue(production, over.cue.id).cues).toEqual([])
    expect(script.cues[0].enabled).toBe(true)
  })
})

describe('Reihenfolge am Anker', () => {
  const chapter = {
    sid: 'k1',
    idx: 0,
    title: 'Eins',
    start: 0,
    duration: 9,
    entries: [
      insert('default:a', 'book_start', 'book_start'),
      insert('default:b', 'chapter_start:k1', 'chapter_start'),
      insert('default:c', 'chapter_start:k1', 'chapter_start'),
      insert('cue:d', 'scene_start:s1', 'scene_start'),
    ],
  }
  it('ordnet nur Einfügungen derselben Stelle', () => {
    expect(anchorKeys(chapter, 'chapter_start:k1')).toEqual(['default:b', 'default:c'])
    const l = layer({ order: { 'chapter_start:k2': ['x'] } })
    const keys = ['default:b', 'default:c']
    expect(moveAtAnchor(l, 'chapter_start', 'chapter_start:k1', keys, 'default:b', -1)).toBe(l)
    // Regeln gelten für jedes Kapitel – ihre Reihenfolge auch
    expect(moveAtAnchor(l, 'chapter_start', 'chapter_start:k1', keys, 'default:c', -1).order).toEqual({ chapter_start: ['default:c', 'default:b'] })
  })
  it('mit Einzelplatzierung gilt die Reihenfolge nur für diese Stelle', () => {
    const l = moveAtAnchor(layer(), 'chapter_start', 'chapter_start:k1', ['default:b', 'cue:d'], 'default:b', 1)
    expect(l.order).toEqual({ 'chapter_start:k1': ['cue:d', 'default:b'] })
  })
})

it('Markierungen im Skript stehen an Kapitelrand, Szenengrenze und Block', () => {
  const data = overview(layer())
  data.structure = [
    {
      sid: 'k1',
      idx: 0,
      title: 'Eins',
      empty: false,
      scenes: [{ id: 's1', label: 'Szene 1', empty: false }],
      blocks: ['b1', 'b2', 'b3'].map((sid) => ({ sid, label: sid, scene_id: sid === 'b1' ? '' : 's1' })),
    },
  ]
  data.script = {
    ...empty,
    sequence: [
      {
        sid: 'k1',
        idx: 0,
        title: 'Eins',
        start: 0,
        duration: 1,
        entries: [
          insert('intro', 'book_start', 'book_start'),
          insert('vor', 'scene_start:s1', 'scene_start'),
          insert('nach', 'scene_end:s1', 'scene_end'),
          insert('block', 'block_after:b1', 'block_after'),
          insert('outro', 'book_end', 'book_end'),
        ],
      },
    ],
  }
  const m = chapterMarkers(data, 'k1')
  expect(m.start.map((e) => e.key)).toEqual(['intro'])
  expect(m.end.map((e) => e.key)).toEqual(['outro'])
  expect(m.before.get('b2')?.[0].key).toBe('vor')
  expect(m.after.get('b3')?.[0].key).toBe('nach')
  expect(m.after.get('b1')?.[0].key).toBe('block')
})

it('beschreibt den Inhalt einer Vorschau, ohne fehlende Einspielungen zu behaupten', () => {
  const base = { skipped: false, count: 0, seconds: 0, outside: 0, boundary: false, titles: [] }
  expect(describeResources(null)).toBe('')
  expect(describeResources(base)).toBe('')
  expect(describeResources({ ...base, outside: 2 })).toContain('2 weitere liegen außerhalb des Ausschnitts')
  expect(describeResources({ ...base, count: 1, titles: ['Intro'], outside: 1 })).toBe(
    'mit 1 Einspielung (Intro); 1 weitere liegt außerhalb des Ausschnitts',
  )
  expect(describeResources({ ...base, skipped: true })).toContain('ausdrücklich ohne')
})
