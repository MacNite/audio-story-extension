import { describe, expect, it } from 'vitest'
import { generatePassword, roleLabel, USERNAME_RE } from './userLogic'

describe('Benutzerverwaltung', () => {
  it('erzeugt lange, gut lesbare Startpasswörter', () => {
    const pw = generatePassword()
    expect(pw.length).toBeGreaterThanOrEqual(10)
    expect(pw).toMatch(/^[a-zA-Z2-9]{4}(-[a-zA-Z2-9]{4}){3}$/)
    expect(pw).not.toMatch(/[01lIO]/)
    expect(generatePassword()).not.toBe(pw)
  })

  it('prüft Benutzernamen wie der Server', () => {
    expect(USERNAME_RE.test('jörg.m')).toBe(true)
    expect(USERNAME_RE.test('anna@familie')).toBe(true)
    expect(USERNAME_RE.test('a')).toBe(false)
    expect(USERNAME_RE.test('mit leerzeichen')).toBe(false)
    expect(USERNAME_RE.test('böse/zeichen')).toBe(false)
  })

  it('benennt die Rollen', () => {
    expect(roleLabel(true)).toBe('Administration')
    expect(roleLabel(false)).toBe('Bearbeitung')
  })
})
