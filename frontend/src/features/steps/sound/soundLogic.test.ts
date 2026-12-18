import { describe, expect, it } from 'vitest'
import type { ChapterOverview, SoundEvent } from '../../../api/sound'
import { designParams } from '../../../api/sound'
import {
  analysisProgress,
  approvalState,
  blockNumber,
  durationByDrag,
  fallbackSummary,
  formatClock,
  formatDb,
  formatMs,
  formatPan,
  groupByScene,
  isAudible,
  laneOf,
  licenseTone,
  moveByDrag,
  tickStep,
  timeToX,
  toggleIn,
  trimStartByDrag,
  xToTime,
} from './soundLogic'

const ev = (over: Partial<SoundEvent> = {}): SoundEvent => ({
  id: 'e1',
  plan_id: 'p',
  project_id: 'pr',
  stable_id: 's1',
  chapter_sid: 'c1',
  scene_id: '1',
  block_sid: 'b1',
  end_block_sid: null,
  sentence_index: null,
  text_ref: '',
  position: 0,
  description: 'Tür knarrt',
  query_en: 'door creak',
  alt_queries: [],
  event_type: 'effect',
  category: '',
  occurrence: 'once',
  rationale: '',
  duration_ms: null,
  anchor: 'block_start',
  offset_ms: 0,
  absolute_ms: null,
  gain_db: 0,
  pan: 0,
  fade_in_ms: 0,
  fade_out_ms: 0,
  loop: false,
  trim_start_ms: 0,
  trim_end_ms: null,
  reverb: 'none',
  duck: true,
  muted: false,
  priority: 'normal',
  confidence: 0.8,
  state: 'open',
  confirmed: false,
  manual: false,
  stale: false,
  origin: 'ai',
  library_asset_id: null,
  candidates: [],
  search_log: [],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  asset: null,
  ...over,
})

const block = (sid: string) => ({ sid, role: 'Erzähler', role_kind: 'narrator', text: 'Text', direction: '', pause_ms: null, fp: sid })

const chapters: ChapterOverview[] = [
  {
    chapter_sid: 'c1',
    title: 'Kapitel 1',
    scenes: [
      { key: 'c1:1', scene_id: '1', blocks: [block('b1'), block('b2')], analyzed: true, events: 2 },
      { key: 'c1:2', scene_id: '', blocks: [block('b3')], analyzed: false, events: 0 },
    ],
  },
]

describe('Soundstudio – Zuordnung und Beschriftung', () => {
  it('ordnet Ereignisarten den Spuren zu', () => {
    expect(laneOf('effect')).toBe('fx')
    expect(laneOf('foley')).toBe('fx')
    expect(laneOf('transition')).toBe('fx')
    expect(laneOf('ambience')).toBe('amb')
    expect(laneOf('silence')).toBe('amb')
    expect(laneOf('music')).toBe('mus')
  })

  it('färbt Lizenzen nach Risiko', () => {
    expect(licenseTone('cc0')).toBe('success')
    expect(licenseTone('own')).toBe('success')
    expect(licenseTone('by')).toBe('info')
    expect(licenseTone('by-sa')).toBe('info')
    expect(licenseTone('by-nc')).toBe('warning')
    expect(licenseTone('unknown')).toBe('warning')
  })

  it('formatiert Zeiten, Pegel und Panorama deutsch', () => {
    expect(formatMs(null)).toBe('–')
    expect(formatMs(1250)).toBe('1,3 s')
    expect(formatMs(-500)).toBe('−0,5 s')
    expect(formatMs(65_000)).toBe('1:05,0')
    expect(formatClock(12.34)).toBe('0:12,3')
    expect(formatClock(-3)).toBe('0:00,0')
    expect(formatDb(-6)).toBe('−6,0 dB')
    expect(formatDb(1.5)).toBe('+1,5 dB')
    expect(formatDb(0)).toBe('0,0 dB')
    expect(formatPan(0.01)).toBe('Mitte')
    expect(formatPan(-0.5)).toBe('50 % links')
    expect(formatPan(1)).toBe('100 % rechts')
  })

  it('übernimmt für die Planung nur die freigaberelevanten Parameter', () => {
    // das Verfahren steuert der Server, es ist nicht Teil der Freigabe
    expect(designParams({ version_id: 'v', method: 'ai', only_missing: true })).toEqual({ version_id: 'v', only_missing: true })
    expect(designParams({ version_id: 'v', method: 'ai', only_missing: false, scene_keys: ['c1:1'] })).toEqual({
      version_id: 'v',
      only_missing: false,
      scene_keys: ['c1:1'],
    })
  })
})

describe('Soundstudio – Szenen', () => {
  it('gruppiert in Skriptreihenfolge und sammelt Ereignisse ohne Anker', () => {
    const events = [
      ev({ id: 'a', block_sid: 'b2', position: 0 }),
      ev({ id: 'b', block_sid: 'b1', position: 1 }),
      ev({ id: 'c', block_sid: 'b1', position: 0 }),
      ev({ id: 'd', block_sid: 'weg' }),
      ev({ id: 'e', block_sid: 'b3', state: 'discarded' }),
    ]
    const { groups, orphans } = groupByScene(chapters, events)
    expect(groups.map((g) => g.key)).toEqual(['c1:1', 'c1:2'])
    expect(groups[0].events.map((e) => e.id)).toEqual(['c', 'b', 'a'])
    expect(groups[0].label).toBe('Kapitel 1 · Szene 1')
    expect(groups[1].label).toBe('Kapitel 1 · Abschnitt 2')
    expect(groups[1].events).toEqual([])
    expect(orphans.map((e) => e.id)).toEqual(['d'])
    // Verworfene nur auf Wunsch
    expect(groupByScene(chapters, events, { showDiscarded: true }).groups[1].events.map((e) => e.id)).toEqual(['e'])
  })

  it('nummeriert Blöcke je Szene und zählt analysierte Szenen', () => {
    expect(blockNumber(chapters[0].scenes[0], 'b2')).toBe('B2')
    expect(blockNumber(chapters[0].scenes[0], 'b3')).toBe('?')
    expect(blockNumber(chapters[0].scenes[0], null)).toBe('–')
    expect(analysisProgress(chapters)).toEqual({ done: 1, total: 2 })
  })
})

describe('Soundstudio – Zeitleiste', () => {
  it('rechnet Zeit und Pixel um und wählt ein lesbares Raster', () => {
    expect(timeToX(2.5, 40)).toBe(100)
    expect(xToTime(100, 40)).toBe(2.5)
    expect(xToTime(100, 0)).toBe(0)
    expect(tickStep(160)).toBe(0.5)
    expect(tickStep(40)).toBe(2)
    expect(tickStep(8)).toBe(10)
  })

  it('verschiebt relativ zum Anker oder absolut, gerundet und begrenzt', () => {
    expect(moveByDrag(ev({ offset_ms: 100 }), 0.234)).toEqual({ offset_ms: 330 })
    expect(moveByDrag(ev({ offset_ms: -59_000 }), -5)).toEqual({ offset_ms: -60_000 })
    expect(moveByDrag(ev({ anchor: 'absolute', absolute_ms: 1000 }), -2)).toEqual({ absolute_ms: 0 })
    expect(moveByDrag(ev({ anchor: 'absolute', absolute_ms: null }), 1.5)).toEqual({ absolute_ms: 1500 })
  })

  it('schneidet den Anfang ab, ohne den Inhalt zeitlich zu verschieben', () => {
    expect(trimStartByDrag(ev({ offset_ms: 0, trim_start_ms: 0 }), 0.5)).toEqual({ trim_start_ms: 500, offset_ms: 500 })
    // nicht vor den Dateianfang
    expect(trimStartByDrag(ev({ offset_ms: 200, trim_start_ms: 100 }), -1)).toEqual({ trim_start_ms: 0, offset_ms: 100 })
    // nicht über das Schnittende hinaus (mindestens 0,1 s bleiben)
    expect(trimStartByDrag(ev({ trim_start_ms: 0, trim_end_ms: 1000 }), 5)).toEqual({ trim_start_ms: 900, offset_ms: 900 })
  })

  it('setzt die Dauer mit Untergrenze', () => {
    expect(durationByDrag(2, 0.555)).toEqual({ duration_ms: 2560 })
    expect(durationByDrag(0.5, -3)).toEqual({ duration_ms: 100 })
  })

  it('Solo hat Vorrang vor Stumm', () => {
    const none = new Set<'fx' | 'amb' | 'mus' | 'narrator' | 'voices'>()
    expect(isAudible('fx', none, none)).toBe(true)
    expect(isAudible('fx', new Set(['fx']), none)).toBe(false)
    expect(isAudible('fx', new Set(['fx']), new Set(['fx']))).toBe(true)
    expect(isAudible('amb', none, new Set(['fx']))).toBe(false)
    const t = toggleIn(new Set(['fx']), 'fx')
    expect(t.size).toBe(0)
    expect(toggleIn(t, 'mus').has('mus')).toBe(true)
  })
})

describe('Soundstudio – Freigabe und Suche', () => {
  it('erlaubt die Freigabe nur ohne blockierende Probleme und verlangt Bestätigung zum Überspringen', () => {
    expect(approvalState(undefined, 0).canApprove).toBe(false)
    const ok = approvalState({ blocking: [], unresolved: [] }, 0)
    expect(ok).toEqual({ canApprove: true, needsSkipConfirm: false, blockingCount: 0, unresolvedCount: 0 })
    const optional = approvalState({ blocking: [], unresolved: [{ event_id: 'x', kind: 'unresolved', message: 'm' }] }, 0)
    expect(optional.canApprove).toBe(true)
    expect(optional.needsSkipConfirm).toBe(true)
    const blocked = approvalState({ blocking: [{ event_id: 'y', kind: 'required_missing', message: 'm' }], unresolved: [] }, 2)
    expect(blocked.canApprove).toBe(false)
    expect(blocked.blockingCount).toBe(3)
    expect(approvalState({ blocking: [], unresolved: [] }, 1).canApprove).toBe(false)
  })

  it('erklärt, wo und warum ausgewichen wurde', () => {
    expect(fallbackSummary(ev())).toBeNull()
    expect(
      fallbackSummary(ev({ search_log: [{ provider: 'summary', used: 'openverse', fallback: 'Freesound nicht erreichbar' }] })),
    ).toBe('Ausweichen auf Openverse: Freesound nicht erreichbar')
    expect(fallbackSummary(ev({ search_log: [{ provider: 'summary', used: 'local' }] }))).toBe('Gefunden über Lokale Bibliothek')
    expect(fallbackSummary(ev({ search_log: [{ provider: 'summary', used: null, fallback: 'Online gesperrt' }] }))).toBe(
      'Keine Treffer: Online gesperrt',
    )
  })
})
