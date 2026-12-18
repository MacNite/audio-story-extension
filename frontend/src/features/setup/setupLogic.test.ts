import { describe, expect, it } from 'vitest'
import { tabFromHash } from './setupLogic'
import { costCell, profileOptionLabel } from './textaiLabels'
import type { Profile } from '../../api/textai'

describe('Einrichtung', () => {
  it('Bereich aus dem URL-Anker', () => {
    expect(tabFromHash('#ki-anbieter')).toBe('ki-anbieter')
    expect(tabFromHash('#ki-verbrauch')).toBe('ki-verbrauch')
    expect(tabFromHash('')).toBe('system')
    expect(tabFromHash('#unbekannt')).toBe('system')
  })

  it('Kosten werden nie als 0 ausgegeben, wenn sie unbekannt sind', () => {
    expect(costCell({ locality: 'local', cost: null, currency: null, cost_unknown: 0, estimated: 0 })).toBe('lokal, keine API-Gebühr')
    expect(costCell({ locality: 'external', cost: '0', currency: null, cost_unknown: 2, estimated: 0 })).toBe('2× Kosten unbekannt')
    expect(costCell({ locality: 'external', cost: '0.0123', currency: 'USD', cost_unknown: 0, estimated: 1 })).toBe('0.0123 USD · 1× geschätzt')
  })

  it('Verbindungsname mit Ort', () => {
    const p = { name: 'OpenAI', locality: 'external', enabled: false } as Profile
    expect(profileOptionLabel(p)).toBe('OpenAI · extern (deaktiviert)')
  })
})
