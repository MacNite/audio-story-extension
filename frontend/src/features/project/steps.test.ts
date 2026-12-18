import { describe, expect, it } from 'vitest'
import { PRODUCTION_STEP, SOUND_STEP, STEP_COUNT, STEP_DEFS, parseStepParam, stepAfterScript, stepDef, stepPath } from './steps'

describe('Schritte', () => {
  it('kennt sieben Schritte mit eindeutigen Schlüsseln; nur das Soundstudio ist optional', () => {
    expect(STEP_COUNT).toBe(7)
    expect(new Set(STEP_DEFS.map((s) => s.key)).size).toBe(7)
    expect(STEP_DEFS.filter((s) => s.optional).map((s) => s.n)).toEqual([SOUND_STEP])
    expect(stepDef(SOUND_STEP).key).toBe('soundstudio')
    expect(stepDef(PRODUCTION_STEP).key).toBe('produktion')
    expect(stepDef(99).n).toBe(1)
  })

  it('adressiert Schritte über ihren Schlüssel', () => {
    expect(stepPath('p1', 1)).toBe('/projekte/p1/schritt/quellen')
    expect(stepPath('p1', 6)).toBe('/projekte/p1/schritt/soundstudio')
    expect(stepPath('p1', 7, 'x=1')).toBe('/projekte/p1/schritt/produktion?x=1')
  })

  it('liest Schlüssel und leitet alte Zahlen-Adressen um', () => {
    expect(parseStepParam('soundstudio')).toEqual({ n: 6, legacy: false })
    expect(parseStepParam('Produktion')).toEqual({ n: 7, legacy: false })
    expect(parseStepParam('3')).toEqual({ n: 3, legacy: true })
    // im Altformat war Schritt 6 die Produktion
    expect(parseStepParam('6')).toEqual({ n: 7, legacy: true })
    expect(parseStepParam('7')).toEqual({ n: 7, legacy: true })
    expect(parseStepParam('0')).toBeNull()
    expect(parseStepParam('42')).toBeNull()
    expect(parseStepParam('unbekannt')).toBeNull()
    expect(parseStepParam(undefined)).toBeNull()
  })

  it('führt nach dem Skript nur bei aktivem Soundstudio dorthin', () => {
    expect(stepAfterScript(true)).toBe(SOUND_STEP)
    expect(stepAfterScript(false)).toBe(PRODUCTION_STEP)
  })
})
