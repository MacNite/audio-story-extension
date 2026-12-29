import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type * as Endpoints from '../../../api/endpoints'
import type { BasisClip, Project, Role, RoleBasis, Voice, VoiceVersion } from '../../../api/types'
import { ToastProvider } from '../../../components/ui/Toast'
import { SaveProvider } from '../../../hooks/useSave'
import VoicesStep from './VoicesStep'
import { basisView, clipUse, originText } from './voiceLogic'

const h = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), createVersion: vi.fn(), overview: vi.fn(), sources: vi.fn(), engines: vi.fn(), setup: vi.fn(), load: vi.fn() }))
vi.mock('../../../api/endpoints', async (orig) => {
  const real = await orig<typeof Endpoints>()
  return {
    ...real,
    voiceApi: { ...real.voiceApi, list: h.list, create: h.create, createVersion: h.createVersion },
    speakerApi: { ...real.speakerApi, overview: h.overview },
    sourceApi: { ...real.sourceApi, list: h.sources },
    systemApi: { ...real.systemApi, ttsEngines: h.engines, setup: h.setup },
    jobApi: { ...real.jobApi, list: async () => [] },
  }
})
vi.mock('./CastingPanel', () => ({ CastingPanel: () => null }))
vi.mock('../../project/StepHeader', () => ({ StepHeader: () => null }))
vi.mock('../../project/ToolSlot', () => ({ ToolPortal: () => null }))
vi.mock('../../../components/player/PlayerContext', () => ({
  usePlayer: () => ({ load: h.load, pause: vi.fn(), isCurrent: () => false, playing: false }),
}))
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
)

const clip = (id: string, extra: Partial<BasisClip> = {}): BasisClip => ({
  id,
  speaker_id: 's1',
  speaker_name: 'Anna',
  source_id: 'q1',
  source_name: 'Folge 1',
  start: 10,
  end: 16,
  duration: 6,
  ref_text: `Text ${id}`,
  score: 0.5,
  favorite: false,
  warnings: [],
  problem: null,
  ...extra,
})
const basis = (clips: BasisClip[], suggested: string | null = clips.find((c) => !c.problem)?.id ?? null): RoleBasis => ({
  required: clips.length > 0,
  suggested_clip_id: suggested,
  message: suggested ? null : 'Keine geeignete Hörprobe – bitte in Schritt 3 zuordnen/erstellen',
  clips,
})
const version = (n: number, clipId: string | null, confirmed: boolean, extra: Partial<VoiceVersion> = {}): VoiceVersion => ({
  id: `v${n}`,
  voice_id: 'voice',
  version: n,
  engine: 'qwen',
  model_id: 'm',
  model_revision: '',
  ref_text: `Gespeichert ${n}`,
  has_ref_audio: true,
  standard_voice: null,
  params: {},
  origin: clipId ? { type: 'reference', clip_id: clipId, start: 10, end: 16 } : { type: 'design', instruct: 'warm' },
  consent_id: null,
  confirmed_at: confirmed ? '2026-01-01T00:00:00Z' : null,
  created_at: '2026-01-01T00:00:00Z',
  basis: { status: clipId ? 'current' : 'none', messages: [], speaker_name: clipId ? 'Anna' : '', source_name: clipId ? 'Folge 1' : '' },
  ...extra,
})
const voice = (kind: Voice['kind'], versions: VoiceVersion[], current: string | null): Voice => ({
  id: 'voice',
  name: 'Lenas Stimme',
  kind,
  role_id: 'r',
  locked: false,
  current_version_id: current,
  roles: ['r'],
  versions,
  candidates: [],
  consents: [],
  consent_active: true,
})
const engine = { engine: 'qwen', label: 'Qwen', clone: true, design: true, standard: true, available: true, languages: [], params: [], cpu_note: '', unavailable_reason: null, test_only: false }

async function show(b: RoleBasis, v?: Voice, clone = { ready: true, message: null as string | null }) {
  h.list.mockResolvedValue({ voices: v ? [v] : [], role_basis: { r: b }, clone_engine: clone, consent_statement: 'Text', test_mode: false })
  h.overview.mockResolvedValue({
    roles: [{ id: 'r', name: 'Lena', kind: 'character', color: '#000', speaker_ids: ['s1'], voice_id: v ? v.id : null, voice_instruct: '', voice_sample: '' } as unknown as Role],
    speakers: [{ id: 's1', name: 'Anna', source_id: 'q1', clips: [] }],
  })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ToastProvider>
          <SaveProvider>
            <VoicesStep projectId="p" project={{ id: 'p', title: 'T' } as Project} step={undefined} steps={[]} />
          </SaveProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return within(await screen.findByTestId('role-voice-card'))
}

beforeEach(() => {
  vi.clearAllMocks()
  h.sources.mockResolvedValue({ sources: [] })
  h.engines.mockResolvedValue([engine])
  h.setup.mockResolvedValue({ piper_voices: [] })
  h.create.mockResolvedValue({})
  h.createVersion.mockResolvedValue({})
})

describe('Stimmgrundlage: Regeln', () => {
  const b = basis([clip('fav', { favorite: true }), clip('alt')])
  it('trennt Vorschlag, Auswahl und Bestätigung', () => {
    expect(basisView(undefined, b).suggested?.id).toBe('fav')
    const v = voice('reference', [version(1, 'alt', true), version(2, 'fav', false)], 'v1')
    const view = basisView(v, b)
    expect([view.active?.id, view.pending?.id, view.suggested]).toEqual(['v1', 'v2', null])
  })
  it('hält einen früher verwendeten Clip nicht für aktiv', () => {
    const v = voice('reference', [version(1, 'fav', true), version(2, 'alt', true)], 'v2')
    expect(clipUse(v, 'fav')).toEqual({ state: 'earlier', version: 1 })
    expect(clipUse(v, 'alt')).toEqual({ state: 'active', version: 2 })
    expect(clipUse(v, 'neu')).toBeNull()
    // wieder aktivierte ältere Version: die neuere, bestätigte ist nicht „noch zu bestätigen“
    expect(basisView({ ...v, current_version_id: 'v1' }, b)).toMatchObject({ active: { id: 'v1' }, pending: null })
  })
  it('nennt die Herkunft jeder Version aus ihrer eigenen Aufzeichnung', () => {
    expect(originText(version(1, 'fav', true))).toMatch(/^Hörprobe Anna · Folge 1 · .+\(6(,0)? s\)$/)
    expect(originText(version(1, null, true))).toContain('nicht aus einer Hörprobe')
  })
})

describe('Stimmenstudio', () => {
  it('bietet mit Hörprobe nur die Referenzstimme an und legt sie erst auf Klick an', async () => {
    const c = await show(basis([clip('fav', { favorite: true }), clip('alt')]))
    const card = c.getByTestId('basis-card')
    expect(card).toHaveAttribute('data-state', 'Vorgeschlagen')
    for (const t of ['Anna', 'Folge 1', 'Favorit', '„Text fav“']) expect(card).toHaveTextContent(t)
    expect(c.queryByTestId('choose-design')).toBeNull()
    expect(c.queryByTestId('choose-standard')).toBeNull()
    expect(h.create).not.toHaveBeenCalled()
    await userEvent.click(c.getByTestId('choose-reference'))
    expect(h.create).toHaveBeenCalledWith('p', expect.objectContaining({ kind: 'reference', role_id: 'r' }))
  })

  it('erklärt fehlende Hörproben mit Link und lässt dann die bewussten Alternativen zu', async () => {
    const c = await show(basis([]))
    expect(c.getByTestId('basis-missing')).toHaveTextContent('Keine geeignete Hörprobe – bitte in Schritt 3 zuordnen/erstellen')
    expect(c.getByRole('link', { name: 'Zu Schritt 3' })).toHaveAttribute('href', '/projekte/p/schritt/sprecher')
    await waitFor(() => expect(c.getByTestId('choose-design')).toBeEnabled())
    expect(c.getByTestId('choose-reference')).toBeDisabled()
  })

  it('weicht bei ungeeigneter Hörprobe oder fehlender Engine nicht aus', async () => {
    const c = await show(basis([clip('x', { problem: 'Referenztext fehlt' })]), undefined, { ready: false, message: 'Das Modell ist nicht geladen.' })
    expect(c.getByTestId('basis-missing')).toHaveTextContent('Referenztext fehlt')
    expect(c.getByTestId('basis-engine')).toHaveTextContent('Das Modell ist nicht geladen.')
    expect(c.getByTestId('choose-reference')).toBeDisabled()
    expect(c.queryByTestId('choose-design')).toBeNull()
  })

  it('zeigt die aktive Referenz auch dann, wenn ein anderer Clip Favorit ist', async () => {
    const c = await show(basis([clip('fav', { favorite: true }), clip('alt')]), voice('reference', [version(1, 'alt', true)], 'v1'))
    const card = c.getByTestId('basis-card')
    expect(card).toHaveAttribute('data-state', 'Aktuell bestätigt (Version 1)')
    expect(card).toHaveTextContent('„Gespeichert 1“')
    await userEvent.click(within(card).getByRole('button', { name: 'Hörprobe anhören' }))
    expect(h.load).toHaveBeenCalledWith(expect.objectContaining({ id: 'ref:v1' }), expect.anything())
    const row = (id: string) => c.getAllByTestId('reference-clip').find((x) => x.dataset.clipId === id)!
    expect(row('alt')).toHaveTextContent('Aktiv (Version 1)')
    expect(row('fav')).toHaveTextContent('Vorgeschlagen')
    await userEvent.click(within(row('fav')).getByRole('button', { name: 'Als Referenz verwenden' }))
    expect(h.createVersion).toHaveBeenCalledWith('voice', { clip_id: 'fav' })
  })

  it('meldet eine überholte Grundlage', async () => {
    const v = version(1, 'weg', true, {
      basis: { status: 'clip_deleted', messages: ['Die Hörprobe wurde in Schritt 3 gelöscht.'], speaker_name: 'Anna', source_name: 'Folge 1' },
    })
    const c = await show(basis([clip('alt')]), voice('reference', [v], 'v1'))
    expect(c.getByTestId('basis-card')).toHaveTextContent('Die Hörprobe wurde in Schritt 3 gelöscht.')
  })

  it('behält eine bestätigte Altstimme und stellt nur nach Rückfrage um', async () => {
    const c = await show(basis([clip('fav')]), voice('design', [version(1, null, true)], 'v1'))
    expect(c.getByTestId('basis-legacy')).toHaveTextContent('wird nicht automatisch ersetzt')
    expect(c.queryByTestId('design-instruct')).toBeNull()
    await userEvent.click(c.getByTestId('basis-switch'))
    expect(h.create).not.toHaveBeenCalled()
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Umstellen' }))
    await waitFor(() => expect(h.create).toHaveBeenCalledWith('p', expect.objectContaining({ kind: 'reference' })))
  })
})
