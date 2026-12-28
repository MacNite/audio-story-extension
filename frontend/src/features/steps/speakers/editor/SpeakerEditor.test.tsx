import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../../api/client'
import type * as Endpoints from '../../../../api/endpoints'
import type { EditorOverview, EditorSource, Role, Source, Speaker, SpeakerOverview, TimelineSegment } from '../../../../api/types'
import { ToastProvider } from '../../../../components/ui/Toast'
import { SpeakerEditor } from './SpeakerEditor'

const h = vi.hoisted(() => ({
  api: { timelineDetail: vi.fn(), words: vi.fn(), assign: vi.fn(), setMode: vi.fn(), undo: vi.fn() },
  player: { playRanges: vi.fn(), stopRanges: vi.fn(), seek: vi.fn(), load: vi.fn(), toggle: vi.fn(), setLoop: vi.fn(), track: null as { id: string } | null },
}))
vi.mock('../../../../api/endpoints', async (orig) => {
  const real = await orig<typeof Endpoints>()
  return {
    ...real,
    speakerApi: { ...real.speakerApi, ...h.api },
    sourceApi: { ...real.sourceApi, peaks: vi.fn().mockRejectedValue(new Error('keine')), regionPeaks: vi.fn().mockRejectedValue(new Error('keine')) },
  }
})
vi.mock('../../../../components/player/PlayerContext', () => ({
  usePlayer: () => ({ ...h.player, playing: false, error: null, audio: null, isCurrent: () => h.player.track !== null }),
  usePlayerTime: () => 0,
}))
vi.mock('../../../../hooks/useTheme', () => ({ useTheme: () => ({ theme: 'light' }) }))
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    disconnect() {}
  },
)

const progress = { total: 3, done: 0, no_speaker: 3, no_role: 3, manual: 0, automatic: 0 }
const src = (id: string, x: Partial<EditorSource> = {}) => ({ id, name: `Folge ${id}`, duration: 30, blocked: null, busy: null, analyzed: false, progress, ...x }) as EditorSource
const info = (x: Partial<EditorOverview> = {}): EditorOverview => ({
  mode: 'separate',
  mode_chosen: true,
  conflicts: [],
  sources: [src('q1'), src('q2')],
  confirmation: { blockers: [], open: { no_speaker: 0, no_role: 0, unclear_role: 0, segments: 0 }, sources: [], confirmed_at: null, stale: false },
  undo: null,
  ...x,
})
const seg = (id: string, start: number, x: Partial<TimelineSegment> = {}) =>
  ({ id, start, end: start + 5, text: `Satz ${id} hier`, speaker_id: null, role_id: null, role_manual: false, manual: false, uncertain: false, overlap: false, word_times: true, ...x }) as TimelineSegment
const speakers = [{ id: 'a', name: 'Anna', color: '#111111' }] as unknown as Speaker[]
const roles = [{ id: 'r', name: 'Lena', color: '#222222', speaker_ids: ['a'], confirmed: true, kind: 'character' }] as unknown as Role[]
const sources = ['q1', 'q2'].map((id) => ({ id, display_name: `Folge ${id}`, original_filename: `${id}.mp3`, chapters: [], duration_s: 30 }) as unknown as Source)

function show(o: { info?: EditorOverview; speakers?: Speaker[]; roles?: Role[] } = {}) {
  const onSourceChange = vi.fn()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = (sourceId: string) => (
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <SpeakerEditor
          projectId="p"
          sources={sources}
          overview={{ speakers: o.speakers ?? speakers, roles: o.roles ?? roles, sources: [] } as unknown as SpeakerOverview}
          info={o.info ?? info()}
          sourceId={sourceId}
          focusAt={null}
          onSourceChange={onSourceChange}
          onCompare={vi.fn()}
        />
      </ToastProvider>
    </QueryClientProvider>
  )
  const r = render(view('q1'))
  return { onSourceChange, switchTo: (id: string) => r.rerender(view(id)) }
}
const block = async (i: number) => (await screen.findAllByTestId('timeline-segment'))[i]
const done = (ids: string[], x: Partial<TimelineSegment> = {}) => ({
  revision: 'neu',
  segment_ids: ids,
  segments: ids.map((id) => seg(id, (Number(id) - 1) * 6, { speaker_id: 'a', role_id: 'r', manual: true, ...x })),
  created_speaker_id: null,
  created_role_id: null,
  linked: [],
  progress,
  undo: null,
})

beforeEach(() => {
  vi.clearAllMocks()
  h.player.track = null
  h.api.timelineDetail.mockResolvedValue({ source_id: 'q1', duration: 30, revision: 'alt', segments: [seg('1', 0), seg('2', 6), seg('3', 12)] })
  h.api.words.mockResolvedValue({ source_id: 'q1', words: {} })
  h.api.assign.mockResolvedValue(done(['1']))
  h.api.undo.mockResolvedValue({ ok: true })
  h.api.setMode.mockResolvedValue({})
})

describe('Manueller Editor', () => {
  it('ist ohne Sprecher und Rollen nutzbar und fragt nur dann nach dem Modus', async () => {
    show({ speakers: [], roles: [], info: info({ mode_chosen: false }) })
    expect(screen.getByTestId('mode-start')).toBeInTheDocument()
    await userEvent.click(screen.getByTestId('mode-one_to_one'))
    expect(h.api.setMode).toHaveBeenCalledWith('p', 'one_to_one')
    await userEvent.click(await block(0))
    expect(screen.getByTestId('editor-inspector')).toHaveTextContent('Satz 1 hier')
    expect(screen.queryByTestId('quick-assign')).toBeNull()
  })

  it('ordnet zu, springt zur nächsten offenen Stelle und spielt nicht ungefragt', async () => {
    show()
    await userEvent.click(await block(0))
    await userEvent.selectOptions(screen.getByTestId('pick-speaker'), 'a')
    await userEvent.selectOptions(screen.getByTestId('pick-role'), 'r')
    await userEvent.click(screen.getByTestId('assign-next'))
    expect(h.api.assign).toHaveBeenCalledWith('p', {
      source_id: 'q1',
      expected_revision: 'alt',
      segment_ids: ['1'],
      parts: [],
      speaker: { action: 'assign', id: 'a' },
      role: { action: 'assign', id: 'r' },
      link_speaker_to_role: false,
    })
    await waitFor(() => expect(screen.getAllByTestId('timeline-segment')[1]).toHaveAttribute('aria-selected', 'true'))
    expect(h.player.playRanges).not.toHaveBeenCalled()
    // Eingaben sind geleert: nichts wird versehentlich auf die nächste Stelle übertragen
    expect(screen.getByTestId('pick-speaker')).toHaveValue('')
  })

  it('behält Auswahl und Eingaben bei einem Fehler und bietet Wiederholen an', async () => {
    h.api.assign.mockRejectedValueOnce(new ApiError(500, 'Server nicht erreichbar'))
    show()
    await userEvent.click(await block(0))
    await userEvent.selectOptions(screen.getByTestId('pick-speaker'), 'a')
    await userEvent.click(screen.getByTestId('assign'))
    expect(await screen.findByText('Server nicht erreichbar')).toBeInTheDocument()
    expect(screen.getByTestId('editor-saved')).toHaveTextContent('Nicht gespeichert')
    expect(screen.getByTestId('pick-speaker')).toHaveValue('a')
    await userEvent.click(screen.getByRole('button', { name: /Erneut/ }))
    expect(h.api.assign).toHaveBeenCalledTimes(2)
  })

  it('verknüpft vorhandene Sprecher und Rollen nur nach Bestätigung', async () => {
    h.api.assign.mockRejectedValueOnce(new ApiError(409, 'Anna und Lena sind noch nicht verknüpft.', null, { code: 'link_required' }))
    show()
    await userEvent.click(await block(0))
    await userEvent.selectOptions(screen.getByTestId('pick-speaker'), 'a')
    await userEvent.selectOptions(screen.getByTestId('pick-role'), 'r')
    await userEvent.click(screen.getByTestId('assign'))
    await userEvent.click(within(await screen.findByTestId('link-required')).getByRole('button', { name: 'Verknüpfen und zuordnen' }))
    expect(h.api.assign.mock.lastCall![1]).toMatchObject({ link_speaker_to_role: true })
  })

  it('Tastatur: Ziffer ordnet zu, Strg+Z nimmt zurück – aber nie beim Tippen', async () => {
    show({ info: info({ undo: { id: 'op', kind: 'assign', label: 'Zuordnung', at: '' } as never }) })
    await userEvent.type(await screen.findByTestId('editor-search'), '1')
    await userEvent.keyboard('{Control>}z{/Control}')
    expect(h.api.assign).not.toHaveBeenCalled()
    expect(h.api.undo).not.toHaveBeenCalled()
    await userEvent.clear(screen.getByTestId('editor-search'))
    await userEvent.click(await block(1))
    await userEvent.keyboard('1')
    expect(h.api.assign.mock.lastCall![1]).toMatchObject({ segment_ids: ['2'], speaker: { id: 'a' }, role: { id: 'r' } })
    await waitFor(() => expect(screen.getByTestId('editor-saved')).toHaveTextContent('Gespeichert'))
    await userEvent.keyboard('{Control>}z{/Control}')
    expect(h.api.undo).toHaveBeenCalledWith('p', 'op')
  })

  it('Mehrfachauswahl: Strg-Klick, Umschalt-Klick, getrennt anhören', async () => {
    show()
    const u = userEvent.setup()
    await u.click(await block(0))
    await u.keyboard('{Control>}')
    await u.click(await block(2))
    await u.keyboard('{/Control}')
    expect(screen.getByTestId('timeline-selection')).toHaveTextContent('2 markiert')
    await u.click(screen.getByTestId('play-selection'))
    expect(h.player.playRanges.mock.lastCall![1]).toEqual([
      [0, 5],
      [12, 17],
    ])
    await u.click(await block(0))
    await u.keyboard('{Shift>}')
    await u.click(await block(2))
    await u.keyboard('{/Shift}')
    expect(screen.getByTestId('timeline-selection')).toHaveTextContent('3 markiert')
    await u.keyboard('{Escape}')
    expect(screen.queryByTestId('timeline-selection')).toBeNull()
    expect(screen.getByTestId('editor-inspector')).toHaveTextContent('Nichts ausgewählt')
  })

  it('teilt ohne Wortzeiten erst nach bestätigter Textstelle und Zeit', async () => {
    h.api.timelineDetail.mockResolvedValue({ source_id: 'q1', duration: 30, revision: 'alt', segments: [seg('1', 0, { word_times: false, text: 'Hallo sagte sie' })] })
    show()
    await userEvent.click(await block(0))
    await userEvent.click(screen.getByRole('button', { name: /Nur einen Teil/ }))
    const box = screen.getByTestId<HTMLTextAreaElement>('part-text')
    await userEvent.click(box)
    box.setSelectionRange(0, 5)
    box.dispatchEvent(new Event('select', { bubbles: true }))
    const take = await screen.findByRole('button', { name: 'Teil auswählen' })
    expect(take).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Schnitt am Ende'), '99')
    expect(take).toBeDisabled()
    await userEvent.clear(screen.getByLabelText('Schnitt am Ende'))
    await userEvent.type(screen.getByLabelText('Schnitt am Ende'), '0:01,5')
    await userEvent.click(take)
    expect(screen.getByTestId('cut-notice')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByTestId('pick-speaker'), 'a')
    await userEvent.click(screen.getByTestId('assign'))
    expect(h.api.assign.mock.lastCall![1]).toMatchObject({ segment_ids: [], parts: [{ segment_id: '1', to_char: 5, to_time: 1.5 }] })
  })

  it('sperrt Schreiben bei laufendem Auftrag, Anhören bleibt möglich', async () => {
    show({ info: info({ sources: [src('q1', { busy: { kind: 'diarize', status: 'running', label: 'Sprechererkennung' } as never })] }) })
    await userEvent.click(await block(0))
    await userEvent.selectOptions(screen.getByTestId('pick-speaker'), 'a')
    expect(screen.getByTestId('assign')).toBeDisabled()
    expect(screen.getByTestId('editor-locked')).toBeInTheDocument()
    await userEvent.click(screen.getByTestId('play-selection'))
    expect(h.player.playRanges).toHaveBeenCalled()
  })

  it('beendet die Wiederholung beim Folgenwechsel', async () => {
    const v = show()
    await block(0)
    h.player.track = { id: 'source:q1' }
    v.switchTo('q1')
    v.switchTo('q2')
    await waitFor(() => expect(h.player.stopRanges).toHaveBeenCalled())
  })

  it('erklärt gesperrte Folgen', () => {
    show({ info: info({ sources: [src('q1', { blocked: 'rights' }), src('q2', { blocked: 'transcript' })] }) })
    expect(screen.getByTestId('blocked-sources')).toHaveTextContent('Rechte nicht bestätigt')
    expect(screen.getByTestId('blocked-sources')).toHaveTextContent('kein Transkript')
  })
})
