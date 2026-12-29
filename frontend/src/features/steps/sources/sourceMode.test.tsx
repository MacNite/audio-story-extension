import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type * as Endpoints from '../../../api/endpoints'
import { SaveProvider } from '../../../hooks/useSave'
import { SourceModeCard } from './SourceModeCard'

const h = vi.hoisted(() => ({ patch: vi.fn(), bible: vi.fn() }))
vi.mock('../../../api/endpoints', async (orig) => {
  const real = await orig<typeof Endpoints>()
  return { ...real, projectApi: { ...real.projectApi, patch: h.patch }, scriptApi: { ...real.scriptApi, bible: h.bible } }
})

const tree = (mode: 'separate_books' | 'same_book_chapters', qc: QueryClient) => (
  <QueryClientProvider client={qc}>
    <MemoryRouter>
      <SaveProvider>
        <SourceModeCard projectId="p" mode={mode} />
      </SaveProvider>
    </MemoryRouter>
  </QueryClientProvider>
)
const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })

beforeEach(() => {
  vi.clearAllMocks()
  h.bible.mockResolvedValue({ content: null, stale: false, stale_reasons: [] })
})

describe('Art der Quellen', () => {
  it('speichert die Umstellung und erklärt die gewählte Art', async () => {
    h.patch.mockResolvedValue({ source_mode: 'same_book_chapters' })
    const qc = client()
    const { rerender } = render(tree('separate_books', qc))
    expect(screen.getByRole('radio', { name: 'Mehrere Hörbücher' })).toBeChecked()
    expect(screen.getByTestId('source-mode-help')).toHaveTextContent('eigenes Werk')
    await userEvent.click(screen.getByRole('radio', { name: 'Kapitel desselben Hörbuchs' }))
    expect(h.patch).toHaveBeenCalledWith('p', { source_mode: 'same_book_chapters' })
    rerender(tree('same_book_chapters', qc))
    expect(screen.getByRole('radio', { name: 'Kapitel desselben Hörbuchs' })).toBeChecked()
    expect(screen.getByTestId('source-mode-help')).toHaveTextContent('Erzählreihenfolge')
  })

  it('kehrt bei einem Fehler zum gespeicherten Stand zurück und zeigt ihn an', async () => {
    h.patch.mockRejectedValue(new Error('x'))
    render(tree('separate_books', client()))
    await userEvent.click(screen.getByRole('radio', { name: 'Kapitel desselben Hörbuchs' }))
    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument())
    expect(screen.getByRole('radio', { name: 'Mehrere Hörbücher' })).toBeChecked()
  })

  it('meldet eine veraltete Serienbibel mit Grund und Link', async () => {
    h.bible.mockResolvedValue({ content: {}, stale: true, stale_reasons: ['Reihenfolge der Quellen seit der Erstellung geändert'] })
    render(tree('same_book_chapters', client()))
    expect(await screen.findByTestId('source-mode-stale')).toHaveTextContent('Reihenfolge der Quellen seit der Erstellung geändert.')
    expect(screen.getByRole('link', { name: 'Zur Serienbibel' })).toHaveAttribute('href', '/projekte/p/schritt/skript?tab=bibel')
  })
})
