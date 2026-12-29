import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type * as Resources from '../../../api/resources'
import type { AudioResource, CueLayer, CueOverview, CueResult, LayerState } from '../../../api/resources'
import { ToastProvider } from '../../../components/ui/Toast'
import { ResourcesTab } from '../sources/ResourcesTab'
import { CuePanel } from './CuePanel'

const h = vi.hoisted(() => ({
  load: vi.fn(),
  api: { list: vi.fn(), cues: vi.fn(), saveCues: vi.fn(), openUploads: vi.fn(), rights: vi.fn(), order: vi.fn(), remove: vi.fn(), patch: vi.fn() },
}))
vi.mock('../../../api/resources', async (orig) => {
  const real = await orig<typeof Resources>()
  return { ...real, resourceApi: { ...real.resourceApi, ...h.api } }
})
vi.mock('../../../components/player/PlayerContext', () => ({
  usePlayer: () => ({ load: h.load, playAt: vi.fn(), pause: vi.fn(), isCurrent: () => false }),
  usePlayerTime: () => 0,
}))

const resource = (id: string, title: string, extra: Partial<AudioResource> = {}): AudioResource => ({
  id,
  title,
  original_filename: `${id}.wav`,
  ext: 'wav',
  resource_type: 'intro',
  default_placement: 'book_start',
  enabled: true,
  status: 'ready',
  error: null,
  notes: [],
  file_missing: false,
  sha256: 'x',
  size_bytes: 1000,
  codec: 'pcm_s16le',
  lossy: false,
  duration_s: 2.5,
  sample_rate: 48000,
  channels: 2,
  bit_rate: null,
  rights_confirmed_at: '2026-01-01T00:00:00Z',
  license_code: 'own',
  license_version: '',
  license_label: 'Eigene Datei',
  author: '',
  source_url: '',
  license_note: '',
  license_problem: null,
  usage: { cues: 0, versions: [], productions: 0 },
  url: `/m/${id}`,
  download: `/m/${id}?download=1`,
  created_at: '',
  ...extra,
})

const layer = (): LayerState => ({ revision: 0, rules: {}, order: {}, skip_all: false, cues: [] })
const result = (extra: Partial<CueResult> = {}): CueResult => ({
  uses: [],
  problems: [],
  sequence: [],
  total_seconds: 0,
  count: 0,
  added_seconds: 0,
  added_bytes: 0,
  ...extra,
})
let server: CueOverview

function show(node: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <MemoryRouter>{node}</MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  )
}
const lastSave = () => h.api.saveCues.mock.calls.at(-1) as [string, CueLayer, LayerState]

// jsdom kennt keinen ResizeObserver (Radix-Kontrollkästchen in Formularen)
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
)

beforeEach(() => {
  vi.clearAllMocks()
  h.api.list.mockResolvedValue({
    resources: [resource('r1', 'Intro'), resource('r2', 'Titelmusik')],
    types: [{ code: 'intro', label: 'Intro', placement: 'book_start' }],
    placements: [{ code: 'book_start', label: 'Einmal am Buchanfang' }],
    licenses: [{ code: 'own', label: 'Eigene Datei' }],
    rights_statement: 'Ich darf diese Datei verwenden.',
  })
  h.api.openUploads.mockResolvedValue([])
  const entry = (id: string, title: string, start: number) => ({
    kind: 'insert' as const,
    key: `default:${id}`,
    anchor: 'book_start',
    scope: 'book_start' as const,
    origin: 'default' as const,
    resource_id: id,
    title,
    start,
    duration: 2.5,
  })
  const full = result({
    count: 2,
    added_seconds: 5,
    added_bytes: 1000,
    uses: ['r1', 'r2'].map((id) => ({
      key: `default:${id}`,
      resource_id: id,
      scope: 'book_start' as const,
      target_sid: null,
      target_label: '',
      origin: 'default' as const,
      count: 1,
      stale: false,
      inactive_reason: null,
    })),
    sequence: [{ sid: 'k1', idx: 0, title: 'Eins', start: 0, duration: 10, entries: [entry('r1', 'Intro', 0), entry('r2', 'Titelmusik', 2.5)] }],
  })
  server = {
    version: { id: 'v1', number: 1, status: 'draft', title: 'T' },
    structure: [
      { sid: 'k1', idx: 0, title: 'Eins', empty: false, scenes: [], blocks: [{ sid: 'b1', label: 'Erzähler: Hallo', scene_id: '' }] },
      { sid: 'k2', idx: 1, title: 'Zwei', empty: false, scenes: [], blocks: [{ sid: 'b2', label: 'Erzähler: Ende', scene_id: '' }] },
    ],
    layers: { script: layer(), production: layer() },
    script: full,
    production: full,
    estimated: true,
  }
  h.api.cues.mockImplementation(async () => server)
  h.api.saveCues.mockImplementation(async (_v: string, name: CueLayer, state: LayerState) => {
    if (state.revision !== server.layers[name].revision) throw new Error('veraltet')
    server = { ...server, layers: { ...server.layers, [name]: { ...state, revision: state.revision + 1 } } }
    return server
  })
})

describe('Abspielreihenfolge (Schritt 7)', () => {
  it('ordnet Einfügungen derselben Stelle und speichert nur die Produktionsebene', async () => {
    const user = userEvent.setup()
    show(<CuePanel projectId="p" versionId="v1" layer="production" />)
    await user.click(await screen.findByRole('button', { name: 'Titelmusik früher abspielen' }))
    await waitFor(() => expect(h.api.saveCues).toHaveBeenCalled())
    expect(lastSave()[1]).toBe('production')
    expect(lastSave()[2].order).toEqual({ book_start: ['default:r2', 'default:r1'] })
  })

  it('schnelle Änderungen bauen aufeinander auf statt sich zu überschreiben', async () => {
    const user = userEvent.setup()
    show(<CuePanel projectId="p" versionId="v1" layer="production" />)
    const rows = await screen.findAllByTestId('cue-resource')
    await user.click(within(rows[0]).getByLabelText('In dieser Produktion'))
    await user.click(within(rows[1]).getByLabelText('In dieser Produktion'))
    await waitFor(() => expect(h.api.saveCues).toHaveBeenCalledTimes(2))
    expect(lastSave()[2].rules).toEqual({ r1: { excluded: true }, r2: { excluded: true } })
  })

  it('„Ohne zusätzliche Audioressourcen“ behält alle Platzierungen', async () => {
    const user = userEvent.setup()
    show(<CuePanel projectId="p" versionId="v1" layer="production" />)
    await user.click(await screen.findByTestId('without-resources'))
    await screen.findByText(/Alle Platzierungen bleiben gespeichert/)
    expect(lastSave()[2].skip_all).toBe(true)
  })

  it('platziert eine Datei in mehreren Kapiteln', async () => {
    const user = userEvent.setup()
    show(<CuePanel projectId="p" versionId="v1" layer="production" />)
    await user.click((await screen.findAllByTestId('add-placement'))[0])
    const dialog = await screen.findByTestId('placement-dialog')
    expect(within(dialog).getByTestId('placement-submit')).toBeDisabled()
    await user.click(within(dialog).getByLabelText('1. Eins'))
    await user.click(within(dialog).getByLabelText('2. Zwei'))
    await user.click(within(dialog).getByTestId('placement-submit'))
    await waitFor(() => expect(h.api.saveCues).toHaveBeenCalled())
    expect(lastSave()[2].cues.map((c) => [c.resource_id, c.scope, c.target_sid])).toEqual([
      ['r1', 'chapter_start', 'k1'],
      ['r1', 'chapter_start', 'k2'],
    ])
  })

  it('zeigt ein veraltetes Ziel an und lässt es neu wählen', async () => {
    server.layers.script.cues = [
      { id: 'c1', resource_id: 'r1', base_cue_id: null, scope: 'block_before', target_sid: 'weg', target_label: 'Eins · Erzähler: Alt', enabled: true },
    ]
    server.production = {
      ...server.production,
      problems: [{ code: 'stale', message: '„Intro“: Das Ziel gibt es nicht mehr.', hint: 'Ziel neu wählen.', resource_id: 'r1', cue_id: 'c1', blocking: true }],
    }
    const user = userEvent.setup()
    show(<CuePanel projectId="p" versionId="v1" layer="production" />)
    await user.click(await screen.findByTestId('reassign-cue'))
    const dialog = await screen.findByTestId('placement-dialog')
    await user.selectOptions(within(dialog).getByTestId('placement-target'), 'b1')
    await user.click(within(dialog).getByTestId('placement-submit'))
    await waitFor(() => expect(h.api.saveCues).toHaveBeenCalled())
    expect(lastSave()[2].cues[0]).toMatchObject({ base_cue_id: 'c1', scope: 'block_before', target_sid: 'b1' })
    // Das Skript selbst bleibt unverändert
    expect(server.layers.script.cues[0].target_sid).toBe('weg')
  })
})

describe('Bibliothek (Schritt 1)', () => {
  it('bestätigt Rechte je Datei und spielt das Original', async () => {
    const r = resource('r1', 'Intro', { rights_confirmed_at: null })
    h.api.list.mockResolvedValue({ ...(await h.api.list()), resources: [r] })
    h.api.rights.mockResolvedValue({ ...r, rights_confirmed_at: '2026-01-01T00:00:00Z' })
    const user = userEvent.setup()
    show(<ResourcesTab projectId="p" disk={undefined} />)
    expect(await screen.findByText('Rechte bestätigen')).toBeInTheDocument()
    await user.click(screen.getByTestId('resource-rights'))
    await waitFor(() => expect(h.api.rights).toHaveBeenCalledWith('r1', true))
    await user.click(screen.getByRole('button', { name: 'Anhören' }))
    expect(h.load).toHaveBeenCalledWith(expect.objectContaining({ id: 'resource:r1', url: '/m/r1' }), { autoplay: true })
  })

  it('nennt vor dem Entfernen die Verwendungen', async () => {
    const r = resource('r1', 'Intro', { usage: { cues: 2, versions: [{ number: 3, title: 'T', cues: 2 }], productions: 1 } })
    h.api.list.mockResolvedValue({ ...(await h.api.list()), resources: [r] })
    h.api.remove.mockResolvedValue({ ok: true, file_removed: false })
    const user = userEvent.setup()
    show(<ResourcesTab projectId="p" disk={undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Intro entfernen' }))
    expect(await screen.findByText(/2 Einzelplatzierungen in Version 3/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Audioressource entfernen' }))
    await waitFor(() => expect(h.api.remove).toHaveBeenCalledWith('r1', true))
  })
})
