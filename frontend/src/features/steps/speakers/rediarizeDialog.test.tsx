import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../api/client'
import type * as Endpoints from '../../../api/endpoints'
import type { SpeakerOverview, SpeakerSource } from '../../../api/types'
import { RediarizeDialog } from './AnalysisPanel'

const h = vi.hoisted(() => ({ preview: vi.fn(), start: vi.fn() }))
vi.mock('../../../api/endpoints', async (orig) => {
  const real = await orig<typeof Endpoints>()
  return { ...real, speakerApi: { ...real.speakerApi, diarizePreview: h.preview } }
})
vi.mock('../../../components/player/PlayerContext', () => ({ usePlayer: () => ({}) }))
// jsdom kennt keinen ResizeObserver (Radix-Kontrollkästchen)
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
)

const analysis: SpeakerOverview['analysis'] = {
  expected_speakers: null,
  preset: null,
  presets: [{ key: 'fast', label: 'Schnell', help: '', model: 'M', installed: true }],
  default: { preset: 'fast', model: 'M', installed: true },
  isolation_available: false,
}
const sources = ['q1', 'q2'].map((id) => ({ id, name: id }) as SpeakerSource)
const preview = (empty_segments: number) => ({ hours: 1, kept_segments: 3, manual_segments: 1, recomputed_segments: 5, protected_speakers: 0, empty_segments })

function Page() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button onClick={() => setOpen(true)}>Öffnen</button>
      <RediarizeDialog projectId="p" analysis={analysis} sources={sources} open={open} onOpenChange={setOpen} onStart={h.start} />
    </>
  )
}
const go = () => screen.getByRole('button', { name: 'Neu erkennen' })

beforeEach(() => {
  vi.clearAllMocks()
  h.start.mockResolvedValue({})
  h.preview.mockImplementation(async (_p: string, ids?: string[]) => preview(ids?.[0] === 'q2' ? 0 : 2))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <Page />
    </QueryClientProvider>,
  )
})

describe('Freigabe bewusst geleerter Abschnitte', () => {
  it('gilt nur für die Vorschau, zu der sie erteilt wurde', async () => {
    const user = userEvent.setup()
    await user.click(screen.getByText('Öffnen'))
    await user.click(await screen.findByTestId('reopen-empty'))
    expect(screen.getByTestId('reopen-empty')).toBeChecked()
    // Andere Folge ohne geleerte Abschnitte und wieder zurück
    await user.selectOptions(screen.getByLabelText('Welche Folgen?'), 'q2')
    await waitFor(() => expect(screen.queryByTestId('reopen-empty')).toBeNull())
    await user.selectOptions(screen.getByLabelText('Welche Folgen?'), '')
    expect(await screen.findByTestId('reopen-empty')).not.toBeChecked()
    // Schließen und erneut öffnen
    await user.click(screen.getByTestId('reopen-empty'))
    await user.click(screen.getByRole('button', { name: 'Abbrechen' }))
    await user.click(screen.getByText('Öffnen'))
    expect(await screen.findByTestId('reopen-empty')).not.toBeChecked()
    await waitFor(() => expect(go()).toBeEnabled())
    await user.click(go())
    await waitFor(() => expect(h.start).toHaveBeenCalledWith(expect.objectContaining({ reopen_empty: false })))
  })

  it('wird übermittelt, wenn sie für diesen Durchlauf erteilt ist', async () => {
    const user = userEvent.setup()
    await user.click(screen.getByText('Öffnen'))
    await user.click(await screen.findByTestId('reopen-empty'))
    await user.click(go())
    await waitFor(() => expect(h.start).toHaveBeenCalledWith(expect.objectContaining({ reopen_empty: true, preset: 'fast' })))
  })

  it('ohne gültige Vorschau startet nichts', async () => {
    h.preview.mockRejectedValue(new ApiError(500, 'Kaputt'))
    const user = userEvent.setup()
    await user.click(screen.getByText('Öffnen'))
    await screen.findByText('Kaputt')
    expect(go()).toBeDisabled()
  })
})
