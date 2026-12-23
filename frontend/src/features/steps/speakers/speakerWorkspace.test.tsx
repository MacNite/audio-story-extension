import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type * as Endpoints from '../../../api/endpoints'
import type { MergePreview, Role, Source, Speaker, SpeakerMatch, SpeakerTimelineData } from '../../../api/types'
import { ToastProvider } from '../../../components/ui/Toast'
import { CompareDialog } from './CompareDialog'
import { SpeakerCard } from './SpeakerCard'
import { SpeakerTimeline } from './SpeakerTimeline'

const h = vi.hoisted(() => ({
  playAt: vi.fn(),
  speaker: {
    compare: vi.fn(),
    merge: vi.fn(),
    different: vi.fn(),
    decideMatch: vi.fn(),
    segments: vi.fn(),
    patchRole: vi.fn(),
    timeline: vi.fn(),
    split: vi.fn(),
  },
  bulkAssign: vi.fn(),
}))
vi.mock('../../../api/endpoints', async (orig) => {
  const real = await orig<typeof Endpoints>()
  return { ...real, speakerApi: { ...real.speakerApi, ...h.speaker }, transcriptApi: { ...real.transcriptApi, bulkAssign: h.bulkAssign } }
})
vi.mock('../../../components/player/PlayerContext', () => ({
  usePlayer: () => ({ playAt: h.playAt, pause: vi.fn(), load: vi.fn(), isCurrent: () => false }),
  usePlayerTime: () => 0,
}))

const speaker = (id: string, name: string, extra: Partial<Speaker> = {}): Speaker => ({
  id,
  label: 'Sprecher A',
  name,
  color: '#336699',
  source_id: 'q1',
  source_name: 'Folge 1',
  speech_seconds: 100,
  segments: 4,
  ambiguous: 0,
  overlap: 0,
  manual: false,
  clips: [],
  has_embedding: true,
  verified: false,
  aliases: [],
  sources: [{ id: 'q1', seconds: 100, segments: 4 }],
  ...extra,
})
const source = (id: string) => ({ id, display_name: `Folge ${id.slice(1)}`, original_filename: `${id}.mp3`, chapters: [], duration_s: 600 }) as unknown as Source
const sources = new Map([source('q1'), source('q2')].map((s) => [s.id, s]))
const role = (id: string, name: string, speaker_ids: string[]) =>
  ({ id, name, speaker_ids, confirmed: true, evidence: [], description: '', kind: 'character', color: '#000000' }) as unknown as Role
const preview = (extra: Partial<MergePreview> = {}): MergePreview => ({
  target: 'b',
  others: ['a'],
  segments: 8,
  moved_segments: 4,
  sources: ['q1', 'q2'],
  roles: [],
  conflicts: [],
  warnings: [],
  ...extra,
})
const example = (source_id: string, start: number) => ({ source_id, start, end: start + 5, quality: 1 })

function show(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>{ui}</ToastProvider>
    </QueryClientProvider>,
  )
}

// jsdom kennt keinen ResizeObserver
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    disconnect() {}
  },
)

beforeEach(() => {
  vi.clearAllMocks()
  h.speaker.merge.mockResolvedValue({ ok: true })
  h.speaker.different.mockResolvedValue({ ok: true })
  h.speaker.decideMatch.mockResolvedValue({ ok: true })
  h.speaker.patchRole.mockResolvedValue({})
})

describe('Stimmen vergleichen', () => {
  const a = speaker('a', 'Sprecher 1')
  const b = speaker('b', 'Anna', { source_id: 'q2', speech_seconds: 20 })
  const match: SpeakerMatch = { id: 'm1', a: 'a', b: 'b', similarity: 0.8, tier: 'review', status: 'pending' }
  const open = (p: Partial<MergePreview> = {}) => {
    h.speaker.compare.mockResolvedValue({
      sides: [
        { id: 'a', examples: [example('q1', 10), example('q1', 50)] },
        { id: 'b', examples: [example('q2', 30)] },
      ],
      preview: preview(p),
    })
    const onDecided = vi.fn()
    show(
      <CompareDialog projectId="p" a={a} b={b} match={match} roles={[]} sources={sources} dialogueIds={new Set()} onClose={vi.fn()} onDecided={onDecided} onSplit={vi.fn()} />,
    )
    return onDecided
  }

  it('spielt Beispiele aus der richtigen Folge und behält den selbst vergebenen Namen', async () => {
    const onDecided = open()
    await screen.findByText(/gehen 4 Abschnitte von „Sprecher 1“ an „Anna“/)
    await userEvent.keyboard('b')
    expect(h.playAt).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'source:q2' }), 30, 35)
    await userEvent.keyboard('aa')
    expect(h.playAt).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'source:q1' }), 50, 55)
    await userEvent.click(screen.getByRole('button', { name: /Gleiche Stimme/ }))
    await waitFor(() => expect(onDecided).toHaveBeenCalled())
    expect(h.speaker.merge).toHaveBeenCalledWith('b', ['a'], false)
  })

  it('verlangt eine ausdrückliche Bestätigung, um eine frühere Entscheidung aufzuheben', async () => {
    open({ conflicts: ['„Anna“ und „Sprecher 1“ wurden als verschiedene Stimmen bestätigt.'] })
    const same = screen.getByRole('button', { name: /Gleiche Stimme/ })
    await userEvent.click(await screen.findByTestId('merge-override').then((x) => {
      expect(same).toBeDisabled()
      return x
    }))
    await userEvent.click(same)
    await waitFor(() => expect(h.speaker.merge).toHaveBeenCalledWith('b', ['a'], true))
  })

  it('merkt sich „verschieden“, „unsicher“ und „später“', async () => {
    open()
    await screen.findByText(/gehen 4 Abschnitte/)
    await userEvent.click(screen.getByRole('button', { name: 'Unterschiedliche Stimmen' }))
    await waitFor(() => expect(h.speaker.different).toHaveBeenCalledWith('a', 'b'))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Unsicher' })).toBeEnabled())
    await userEvent.click(screen.getByRole('button', { name: 'Unsicher' }))
    await waitFor(() => expect(h.speaker.decideMatch).toHaveBeenCalledWith('m1', 'unsure'))
  })
})

describe('Sprecherkarte', () => {
  const s = speaker('a', 'Anna', { sources: [{ id: 'q1', seconds: 50, segments: 1 }, { id: 'q2', seconds: 50, segments: 1 }], segments: 2 })
  const roles = [role('r1', 'Lena', ['a']), role('r2', 'Möwe', ['x']), role('r3', 'Kapitän', [])]

  it('verknüpft weitere Rollen, ohne bestehende zu lösen', async () => {
    show(<SpeakerCard projectId="p" speaker={s} speakers={[s]} roles={roles} sources={sources} onCompare={vi.fn()} />)
    await userEvent.selectOptions(screen.getByTestId('speaker-role-select'), 'r2')
    await waitFor(() => expect(h.speaker.patchRole).toHaveBeenCalledTimes(1))
    expect(h.speaker.patchRole).toHaveBeenCalledWith('r2', { speaker_ids: ['x', 'a'] })
    await userEvent.click(screen.getByRole('button', { name: 'Rolle „Lena“ von Anna lösen' }))
    await waitFor(() => expect(h.speaker.patchRole).toHaveBeenLastCalledWith('r1', { speaker_ids: [] }))
  })

  it('spielt jeden Abschnitt aus seiner eigenen Folge ab', async () => {
    const seg = (id: string, source_id: string, start: number) => ({ id, source_id, start, end: start + 3, text: `Satz ${id}`, role_id: null })
    h.speaker.segments.mockResolvedValue([seg('g1', 'q1', 5), seg('g2', 'q2', 40)])
    show(<SpeakerCard projectId="p" speaker={s} speakers={[s]} roles={roles} sources={sources} onCompare={vi.fn()} />)
    await userEvent.click(screen.getByRole('button', { name: 'Abschnitte prüfen & zuordnen' }))
    const rows = await screen.findAllByTestId('speaker-segment')
    await userEvent.click(within(rows[1]).getByRole('button', { name: /anhören/ }))
    expect(h.playAt).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'source:q2' }), 40, 43)
  })
})

describe('Zeitleiste', () => {
  const seg = (id: string, start: number, speaker_id: string | null) => ({
    id,
    start,
    end: start + 4,
    speaker_id,
    text: `Satz ${id}`,
    manual: false,
    uncertain: id === 'g2',
    overlap: false,
  })
  const data: SpeakerTimelineData = {
    source_id: 'q1',
    duration: 60,
    turns: [[0, 4, 'a', 0, 0]],
    segments: [seg('g1', 0, 'a'), seg('g2', 10, 'b'), seg('g3', 20, 'a'), seg('g4', 30, null)],
  }
  const speakers = [speaker('a', 'Anna', { segments: 5 }), speaker('b', 'Ben', { segments: 1 })]

  it('Klick spielt, Tastatur markiert, Markierte werden gemeinsam zugeordnet', async () => {
    h.speaker.timeline.mockResolvedValue(data)
    h.bulkAssign.mockResolvedValue({ updated: 2 })
    show(
      <SpeakerTimeline projectId="p" sources={[source('q1')]} speakers={speakers} sourceId={null} focusAt={null} onSourceChange={vi.fn()} onCompare={vi.fn()} />,
    )
    const items = await screen.findAllByTestId('timeline-segment')
    expect(items.map((x) => x.getAttribute('data-segment-id'))).toContain('g4') // nicht zugeordnet bleibt sichtbar
    const second = screen.getByRole('option', { name: /Ben \(unsicher\)/ })
    await userEvent.click(second)
    expect(h.playAt).toHaveBeenCalledWith(expect.objectContaining({ id: 'source:q1' }), 10, 14)
    screen.getByRole('listbox').focus()
    await userEvent.keyboard('{Home} {ArrowDown} ')
    const bar = screen.getByTestId('timeline-selection')
    expect(bar).toHaveTextContent('2 markiert')
    await userEvent.selectOptions(within(bar).getByLabelText('Markierte zuordnen an'), 'b')
    await userEvent.click(within(bar).getByRole('button', { name: 'Zuordnen' }))
    await waitFor(() => expect(h.bulkAssign).toHaveBeenCalledWith({ segment_ids: ['g1', 'g3'], speaker_id: 'b' }))
    await waitFor(() => expect(screen.queryByTestId('timeline-selection')).not.toBeInTheDocument())
  })

  it('zwei Spuren lassen sich direkt vergleichen', async () => {
    h.speaker.timeline.mockResolvedValue(data)
    const onCompare = vi.fn()
    show(
      <SpeakerTimeline projectId="p" sources={[source('q1')]} speakers={speakers} sourceId={null} focusAt={null} onSourceChange={vi.fn()} onCompare={onCompare} />,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Anna' }))
    await userEvent.click(screen.getByRole('button', { name: 'Ben' }))
    await userEvent.click(screen.getByRole('button', { name: 'Zwei Spuren vergleichen' }))
    expect(onCompare).toHaveBeenCalledWith('a', 'b')
  })
})
