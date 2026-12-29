import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CLIENT_ID } from '../api/client'
import type * as Endpoints from '../api/endpoints'
import { useLiveEvents } from './useLiveEvents'

const h = vi.hoisted(() => ({ list: vi.fn(), changes: vi.fn() }))
vi.mock('../api/endpoints', async (orig) => {
  const real = await orig<typeof Endpoints>()
  return { ...real, jobApi: { ...real.jobApi, list: h.list, changes: h.changes } }
})

function start() {
  const qc = new QueryClient()
  const reload = vi.spyOn(qc, 'invalidateQueries')
  renderHook(() => useLiveEvents('p'), { wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider> })
  return () => reload.mock.calls.filter(([f]) => JSON.stringify(f?.queryKey) === '["p","p"]').length
}

beforeEach(() => {
  vi.useFakeTimers()
  h.list.mockResolvedValue([])
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('Änderungen aus anderen Ansichten', () => {
  it('Live: fremde Änderungen laden neu, eigene nicht', async () => {
    const listeners = new Map<string, (ev: MessageEvent) => void>()
    vi.stubGlobal(
      'EventSource',
      class {
        readyState = 1
        onopen = null
        onerror = null
        addEventListener(type: string, fn: (ev: MessageEvent) => void) {
          listeners.set(type, fn)
        }
        close() {}
      },
    )
    const reloads = start()
    const send = async (origin?: string) => {
      const data = JSON.stringify({ type: 'project', project_id: 'p', data: { what: 'speakers', origin } })
      act(() => listeners.get('project')!({ data, lastEventId: '1-1' } as MessageEvent))
      await act(() => vi.advanceTimersByTimeAsync(300))
    }
    await send(CLIENT_ID)
    expect(reloads()).toBe(0)
    await send('anderer-tab')
    expect(reloads()).toBe(1)
    await send()
    expect(reloads()).toBe(2)
  })

  it('Abfragebetrieb: lädt nur neu, wenn sich der Projektstand geändert hat', async () => {
    vi.stubGlobal('EventSource', undefined)
    h.changes.mockResolvedValue({ revision: '1-0' })
    const reloads = start()
    await act(() => vi.advanceTimersByTimeAsync(3100))
    expect(reloads()).toBe(1) // erster Abgleich
    await act(() => vi.advanceTimersByTimeAsync(6000))
    expect(reloads()).toBe(1)
    h.changes.mockResolvedValue({ revision: '2-0' })
    await act(() => vi.advanceTimersByTimeAsync(3000))
    expect(reloads()).toBe(2)
  })
})
