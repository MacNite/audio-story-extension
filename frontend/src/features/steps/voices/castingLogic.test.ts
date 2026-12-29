import { describe, expect, it } from 'vitest'
import type { CastingPerson } from '../../../api/types'
import { canDesign, castingHint, defaultSelection, matchLabel, originLabel, planSelection, sortPersons, usageText } from './castingLogic'

function person(over: Partial<CastingPerson>): CastingPerson {
  return {
    key: over.role_id ?? `bible:${(over.name ?? 'x').toLowerCase()}`,
    name: 'Frieda',
    role_id: null,
    role_kind: null,
    role_origin: null,
    color: null,
    description: '',
    bible_name: null,
    bible_description: '',
    bible_match: null,
    linked_name: null,
    blocks: 0,
    scenes: 0,
    voice: null,
    brief: { instruct: '', sample: '', origin: '' },
    status: 'role_missing',
    ignored: false,
    ...over,
  }
}

const voice = (over: Partial<NonNullable<CastingPerson['voice']>> = {}) => ({
  id: 'v1',
  name: 'Stimme',
  kind: 'design' as const,
  locked: false,
  confirmed: false,
  versions: 0,
  candidates: 0,
  ...over,
})

describe('Besetzungsabgleich', () => {
  it('entwirft nur für Rollen ohne bestätigte, nicht gesperrte Designstimme', () => {
    expect(canDesign(person({ role_id: null }))).toBe(false)
    expect(canDesign(person({ role_id: 'r1', status: 'voice_missing' }))).toBe(true)
    expect(canDesign(person({ role_id: 'r1', voice: voice() }))).toBe(true)
    expect(canDesign(person({ role_id: 'r1', voice: voice({ confirmed: true }) }))).toBe(false)
    expect(canDesign(person({ role_id: 'r1', voice: voice({ locked: true }) }))).toBe(false)
    expect(canDesign(person({ role_id: 'r1', voice: voice({ kind: 'reference' }) }))).toBe(false)
  })

  it('wählt offene Personen vor, aber keine ausgeblendeten oder besetzten', () => {
    const ps = [
      person({ name: 'Mimi', bible_name: 'Mimi', key: 'bible:mimi' }),
      person({ name: 'Ole', key: 'outline:ole', ignored: true }),
      person({ name: 'Jonte', role_id: 'r1', status: 'voice_missing' }),
      person({ name: 'Erzähler', role_id: 'r2', status: 'ready', voice: voice({ confirmed: true }) }),
      person({ name: 'Frieda', role_id: 'r3', status: 'confirm', voice: voice() }),
    ]
    expect([...defaultSelection(ps)].sort()).toEqual(['bible:mimi', 'r1'])
  })

  it('entwirft keine Stimme für Rollen mit Hörproben und legt eingeschränkt keine Rollen an', () => {
    const ps = [
      person({ name: 'Mimi', bible_name: 'Mimi', key: 'bible:mimi' }),
      person({ name: 'Ole', key: 'outline:ole' }),
      person({ name: 'Lena', role_id: 'r1', status: 'voice_missing', reference_required: true }),
      person({ name: 'Jonte', role_id: 'r2', status: 'voice_missing' }),
    ]
    expect(canDesign(ps[2])).toBe(false)
    expect([...defaultSelection(ps, true)]).toEqual(['r2'])
    const plan = planSelection(ps, new Set(ps.map((p) => p.key)), true)
    expect(plan).toMatchObject({ createFromBible: [], createManual: [], designRoles: ['r2'] })
  })

  it('teilt die Auswahl in Rollen anlegen, Vorgaben und Stimmdesign', () => {
    const ps = [
      person({ name: 'Mimi', bible_name: 'Hafenkatze Mimi', key: 'bible:mimi' }),
      person({ name: 'Greta', key: 'outline:greta' }),
      person({ name: 'Jonte', role_id: 'r1', status: 'voice_missing' }),
      person({ name: 'Ansage', role_id: 'r2', status: 'confirm', voice: voice({ kind: 'standard' }) }),
    ]
    const plan = planSelection(ps, new Set(['bible:mimi', 'outline:greta', 'r1', 'r2']))
    expect(plan).toEqual({
      createFromBible: ['Hafenkatze Mimi'],
      createManual: ['Greta'],
      briefRoles: ['r1', 'r2'],
      designRoles: ['r1'],
    })
  })

  it('sortiert nach offenem Handlungsbedarf, dann nach Sprechanteil', () => {
    const ps = sortPersons([
      person({ name: 'Fertig', role_id: 'a', status: 'ready' }),
      person({ name: 'Klein', role_id: 'b', status: 'voice_missing', blocks: 1 }),
      person({ name: 'Groß', role_id: 'c', status: 'voice_missing', blocks: 9 }),
      person({ name: 'Neu', key: 'bible:neu' }),
      person({ name: 'Weg', key: 'bible:weg', ignored: true }),
    ])
    expect(ps.map((p) => p.name)).toEqual(['Neu', 'Groß', 'Klein', 'Fertig', 'Weg'])
  })

  it('fasst den Stand für Skript und Bibel zusammen', () => {
    const summary = { role_missing: 2, voice_missing: 1, confirm: 0, locked: 0, ready: 3, total: 6, script_missing: 1, ignored: 0 }
    expect(castingHint({ summary })).toBe('2 Personen ohne Rolle · 1 Rolle ohne Stimme')
    expect(castingHint({ summary: { ...summary, role_missing: 0, voice_missing: 0 } })).toBe('')
  })

  it('beschreibt Herkunft, Verknüpfung und Verwendung', () => {
    expect(originLabel(person({ key: 'outline:greta' }))).toBe('nur im Handlungsplan')
    expect(originLabel(person({ key: 'bible:mimi' }))).toBe('nur in der Serienbibel')
    expect(originLabel(person({ role_id: 'r', role_origin: 'outline' }))).toBe('neu im Handlungsplan')
    expect(matchLabel(person({ bible_name: 'Frieda Larsen', bible_match: 'partial' }))).toBe('Teilname von „Frieda Larsen“')
    expect(matchLabel(person({ bible_name: 'Frieda', bible_match: 'name' }))).toBeNull()
    expect(matchLabel(person({ name: 'Jonte', bible_name: 'Jonte', bible_match: 'linked' }))).toBeNull()
    expect(matchLabel(person({ name: 'Opa', bible_name: 'Jonte', bible_match: 'linked' }))).toBe('verknüpft mit „Jonte“')
    expect(usageText({ blocks: 1, scenes: 2 })).toBe('1 Skriptblock · 2 Szenen im Handlungsplan')
    expect(usageText({ blocks: 0, scenes: 0 })).toBe('kommt im aktuellen Skript nicht vor')
  })
})
