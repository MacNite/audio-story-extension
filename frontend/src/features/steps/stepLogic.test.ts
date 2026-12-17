import { describe, expect, it } from 'vitest'
import type { CatalogModel, ProductionPlan, ScriptBlock, ScriptVersionDetail } from '../../api/types'
import { missingRequired } from '../setup/setupLogic'
import { findSegmentAt, usageOf, usageToFlags } from './common'
import { describeEstimate } from './production/productionLogic'
import { approvalBlockers, isScriptSaveKey, saveApprovalBlocker } from './script/scriptLogic'

const block = (over: Partial<ScriptBlock> = {}): ScriptBlock => ({
  id: 'b',
  stable_id: 'b',
  chapter_id: 'c',
  position: 0,
  scene_id: 's',
  role_id: 'r1',
  voice_id: null,
  text: 'Hallo.',
  direction: '',
  pause_ms: 400,
  sfx: [],
  music: null,
  manual: false,
  origin: 'llm',
  words: 1,
  has_bracket_direction: false,
  ...over,
})

const version = (blocks: ScriptBlock[], missing: Record<string, number> = {}): ScriptVersionDetail =>
  ({
    id: 'v',
    number: 1,
    status: 'draft',
    mode: 'template',
    title: 'Test',
    note: '',
    created_at: '',
    updated_at: '',
    approved_at: null,
    parent_id: null,
    settings: {},
    outline: {},
    bible_version: null,
    chapters: [],
    blocks,
    stats: { words: 1, seconds: 1, missing_casting: missing, per_chapter: {}, estimate_basis: '' },
  }) as ScriptVersionDetail

describe('Freigabesperre des Skripts', () => {
  const roles = new Map([['r1', 'Lena']])

  it('lässt eine saubere Fassung zu', () => {
    expect(approvalBlockers(version([block()]), roles)).toEqual([])
  })

  it('nennt fehlende Besetzung, Klammer-Regie und leere Blöcke', () => {
    const v = version(
      [
        block({ has_bracket_direction: true }),
        block({ text: '  ', pause_ms: 0 }),
        block({ text: ' ', pause_ms: 0 }),
        block({ text: '', pause_ms: 0, sfx: [{ asset_id: 'a' } as never] }),
      ],
      { Lena: 3 },
    )
    v.stats.missing_casting_roles = [{ role_id: 'r1', name: 'Lena (alt)', blocks: 3 }]
    expect(approvalBlockers(v, roles)).toEqual([
      'Ohne Stimme: Lena (3 Blöcke)',
      '1 Block enthält Regie in Klammern im gesprochenen Text – bitte in die Regie-Notiz verschieben.',
      '2 Blöcke ohne Inhalt.',
    ])
  })

  it('zeigt fehlende Besetzung älterer Server unter dem Rollennamen', () => {
    // missing_casting ist nach Rollenname geschlüsselt, nicht nach Rollen-ID
    expect(approvalBlockers(version([block()], { Lena: 2 }), new Map())).toEqual(['Ohne Stimme: Lena (2 Blöcke)'])
  })

  it('erlaubt reine Pausen- und Geräuschblöcke', () => {
    expect(approvalBlockers(version([block(), block({ text: '', pause_ms: 800 })]), roles)).toEqual([])
  })

  it('sperrt leere Fassungen und ignoriert freigegebene', () => {
    expect(approvalBlockers(version([]), roles)).toContain('Die Fassung enthält noch keinen gesprochenen Text.')
    expect(approvalBlockers(version([block({ text: '', pause_ms: 500 })]), roles)).toContain(
      'Die Fassung enthält noch keinen gesprochenen Text.',
    )
    expect(approvalBlockers({ ...version([]), status: 'approved' }, roles)).toEqual([])
  })
})

describe('Freigabe und Speicherstand', () => {
  const clean = { errors: {}, running: 0, queued: 0 }

  it('gibt frei, wenn alles gespeichert ist', () => {
    expect(saveApprovalBlocker(clean)).toBeNull()
  })

  it('sperrt die Freigabe, solange eine Skript-Speicherung fehlgeschlagen ist', () => {
    const b = saveApprovalBlocker({ ...clean, errors: { 'block:b1:text': { message: 'Server nicht erreichbar.', hint: null } } })
    expect(b?.kind).toBe('failed')
    expect(b?.message).toBe('Ungespeicherte Änderungen – bitte Fehler beheben.')
    expect(b?.hint).toContain('1 Änderung konnte nicht gespeichert werden (Server nicht erreichbar.)')
    // Fehler haben Vorrang vor laufenden Speicherungen
    expect(saveApprovalBlocker({ errors: { 'move:b2': { message: 'x', hint: null } }, running: 2, queued: 1 })?.kind).toBe('failed')
  })

  it('meldet laufende oder wartende Speicherungen', () => {
    expect(saveApprovalBlocker({ ...clean, running: 1 })).toMatchObject({ kind: 'pending', message: 'Ungespeicherte Änderungen – bitte warten.' })
    expect(saveApprovalBlocker({ ...clean, queued: 1 })?.kind).toBe('pending')
  })

  it('ignoriert Speicherfehler anderer Schritte', () => {
    expect(isScriptSaveKey('block:b1:direction')).toBe(true)
    expect(isScriptSaveKey('version-title:v1')).toBe(true)
    expect(isScriptSaveKey('segment:s1')).toBe(false)
    expect(saveApprovalBlocker({ ...clean, errors: { 'segment:s1': { message: 'x', hint: null } } })).toBeNull()
  })
})

describe('Produktionsschätzung', () => {
  const plan = (estimate: ProductionPlan['estimate']): ProductionPlan => ({
    version: null,
    draft_id: null,
    estimate,
    voices: [],
    disk: { total: 1, used: 0, free: 1 },
    problems: [],
    ready: false,
  })

  it('verlangt eine Messung statt erfundener Zahlen', () => {
    const text = describeEstimate(
      plan({ sentences: 20, cached: 0, audio_seconds: 50, compute_seconds: null, mix_seconds: null, unknown_engines: ['qwen3'], bytes_needed: 1, basis: {} }),
    )
    expect(text).toContain('Rechenzeit unbekannt (erst Probesynthese messen)')
  })

  it('nutzt gemessene Rechenzeit und Cache', () => {
    const text = describeEstimate(
      plan({ sentences: 20, cached: 5, audio_seconds: 50, compute_seconds: 100, mix_seconds: 20, unknown_engines: [], bytes_needed: 1, basis: {} }),
    )
    expect(text).toBe('20 Sätze · ca. 50 Sek. Audio · 5 bereits im Cache · Rechenzeit ca. 2 Min.')
    expect(describeEstimate(plan(null))).toBe('Keine Schätzung möglich.')
  })
})

describe('Einrichtung', () => {
  it('wählt nur fehlende Pflichtmodelle vor', () => {
    const m = (key: string, required: boolean, installed: boolean) => ({ key, required, installed }) as CatalogModel
    expect(missingRequired([m('asr', true, false), m('tts', true, true), m('extra', false, false)])).toEqual(['asr'])
  })
})

describe('Gemeinsame Hilfen', () => {
  const segs = [
    { start: 0, end: 2 },
    { start: 2.5, end: 5 },
    { start: 8, end: 9 },
  ]
  it('findet den Abschnitt zur Abspielzeit', () => {
    expect(findSegmentAt(segs, 0)).toBe(0)
    expect(findSegmentAt(segs, 3)).toBe(1)
    expect(findSegmentAt(segs, 6.5)).toBe(-1)
    expect(findSegmentAt(segs, 8.5)).toBe(2)
    expect(findSegmentAt([], 1)).toBe(-1)
  })
  it('übersetzt die Verwendung einer Quelle', () => {
    expect(usageOf({ use_text: true, use_voice: false })).toBe('text')
    expect(usageOf({ use_text: true, use_voice: true })).toBe('both')
    expect(usageToFlags('voice')).toEqual({ use_text: false, use_voice: true })
  })
})
