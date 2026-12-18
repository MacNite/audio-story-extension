import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, setFetch } from '../../api/client'
import { costLabel, targetLabel, type Plan, type PlanSubtask } from '../../api/textai'
import type { Job } from '../../api/types'
import { ToastProvider } from '../ui/Toast'
import { apiCode, isAiJob, isAiJobKind, userParams } from './aiLogic'
import { useAiStart } from './useAiStart'

function subtask(over: Partial<PlanSubtask>): PlanSubtask {
  return {
    task: 'outline',
    label: 'Handlung planen',
    profile_id: 'p1',
    model: 'test-modell',
    origin: 'aufgabe',
    model_origin: 'aufgabe',
    fallback_enabled: false,
    fallback_profile_id: null,
    fallback_model: null,
    locality: 'external',
    kind: 'openai',
    kind_label: 'OpenAI',
    profile_name: 'OpenAI Schreiben',
    revision: 1,
    target: 'https://api.openai.com/v1',
    usable: true,
    blocked_reason: null,
    overrides: {},
    level: 1,
    categories: [{ id: 'zusammenfassungen', label: 'Geprüfte Zusammenfassungen' }],
    description: '',
    consent_required: true,
    consent_valid: false,
    fallback: null,
    estimate: {
      requests: 1,
      input_tokens: 1200,
      output_tokens: 800,
      preview: 'SYSTEM: Erfundene Vorschau\nUSER: Möwenhausen',
      rules: ['Bei ungültiger Antwort bis zu 2 Korrekturanfrage(n).'],
      sources: [{ ref: 'Q1', name: 'Testquelle' }],
      note: null,
      max_requests: 3,
      cost: { basis: 'nicht_verfuegbar', currency: null, expected: null, max: null },
    },
    ...over,
  }
}

function plan(over: Partial<Plan>, st: Partial<PlanSubtask> = {}): Plan {
  return {
    plan_id: 'plan-1',
    job_kind: 'outline',
    params: { version_id: 'v1' },
    hash: 'h',
    subtasks: [subtask(st)],
    consent_required: true,
    external: true,
    usable: true,
    ...over,
  }
}

const job = { id: 'job-1', project_id: 'proj', kind: 'outline', status: 'queued', params: {}, result: {} } as unknown as Job

interface Call {
  url: string
  method: string
  body: unknown
}

function mockServer(planResp: Plan) {
  const calls: Call[] = []
  setFetch(async (url, init) => {
    const method = init?.method ?? 'GET'
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null })
    if (url.includes('/textai/plan')) return new Response(JSON.stringify(planResp), { status: 200 })
    if (url.includes('/consent')) return new Response(JSON.stringify({ plan_id: 'plan-1', consents: [] }), { status: 200 })
    return new Response('{}', { status: 200 })
  })
  return calls
}

function Wrap({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return (
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <MemoryRouter>{children}</MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>
  )
}

function Harness({ start }: { start: (planId: string | null) => Promise<Job> }) {
  const ai = useAiStart()
  return (
    <>
      <button type="button" onClick={() => void ai.start({ projectId: 'proj', kind: 'outline', params: { version_id: 'v1' }, start })}>
        Handlungsplan erzeugen
      </button>
      {ai.dialog}
    </>
  )
}

describe('Text-KI-Start mit Übertragungsvorschau', () => {
  beforeEach(() => {
    document.cookie = 'hoerwerk_csrf=t'
  })
  afterEach(() => setFetch((i, init) => fetch(i, init)))

  it('startet lokale Aufträge ohne Dialog mit der Plan-ID', async () => {
    const calls = mockServer(plan({ consent_required: false, external: false }, { locality: 'local', consent_required: false }))
    const start = vi.fn().mockResolvedValue(job)
    render(<Harness start={start} />, { wrapper: Wrap })
    await userEvent.click(screen.getByRole('button', { name: 'Handlungsplan erzeugen' }))
    await waitFor(() => expect(start).toHaveBeenCalledWith('plan-1'))
    expect(screen.queryByTestId('transfer-preview')).not.toBeInTheDocument()
    expect(calls.some((c) => c.url.includes('/consent'))).toBe(false)
  })

  it('zeigt vor externer Übertragung Ziel, Kosten und Vorschau; Abbrechen sendet nichts', async () => {
    const calls = mockServer(plan({}))
    const start = vi.fn().mockResolvedValue(job)
    render(<Harness start={start} />, { wrapper: Wrap })
    await userEvent.click(screen.getByRole('button', { name: 'Handlungsplan erzeugen' }))
    const dlg = await screen.findByTestId('transfer-preview')
    expect(dlg).toHaveTextContent('https://api.openai.com/v1')
    expect(dlg).toHaveTextContent('Kosten unbekannt (kein Preis hinterlegt)')
    expect(dlg).toHaveTextContent('Geprüfte Zusammenfassungen')
    expect(dlg).toHaveTextContent('Q1')
    await userEvent.click(screen.getByText('Textvorschau der ersten Anfrage anzeigen'))
    expect(screen.getByTestId('transfer-preview-text')).toHaveTextContent('Möwenhausen')
    await userEvent.click(screen.getByTestId('consent-cancel'))
    await waitFor(() => expect(screen.queryByTestId('transfer-preview')).not.toBeInTheDocument())
    expect(start).not.toHaveBeenCalled()
    expect(calls.filter((c) => c.method === 'POST' && !c.url.includes('/textai/plan'))).toHaveLength(0)
  })

  it('„Nur diesen Auftrag freigeben“ erteilt die Freigabe für die Plan-ID und startet dann', async () => {
    const calls = mockServer(plan({}))
    const start = vi.fn().mockResolvedValue(job)
    render(<Harness start={start} />, { wrapper: Wrap })
    await userEvent.click(screen.getByRole('button', { name: 'Handlungsplan erzeugen' }))
    await userEvent.click(await screen.findByTestId('consent-job'))
    await waitFor(() => expect(start).toHaveBeenCalledWith('plan-1'))
    const consent = calls.find((c) => c.url.includes('/textai/plans/plan-1/consent'))
    expect(consent?.body).toEqual({ scope: 'job' })
    // Freigabe vor dem Start
    expect(calls.findIndex((c) => c.url.includes('/consent'))).toBeLessThan(calls.length)
    await waitFor(() => expect(screen.queryByTestId('transfer-preview')).not.toBeInTheDocument())
  })

  it('„Für diese Aufgabe im Projekt merken“ nutzt den Bereich task', async () => {
    const calls = mockServer(plan({}))
    const start = vi.fn().mockResolvedValue(job)
    render(<Harness start={start} />, { wrapper: Wrap })
    await userEvent.click(screen.getByRole('button', { name: 'Handlungsplan erzeugen' }))
    await userEvent.click(await screen.findByTestId('consent-task'))
    await waitFor(() => expect(start).toHaveBeenCalled())
    expect(calls.find((c) => c.url.includes('/consent'))?.body).toEqual({ scope: 'task' })
  })

  it('gesperrte Aufgabe: Grund und Abhilfe, kein Auftrag', async () => {
    mockServer(plan({ usable: false, consent_required: false }, { usable: false, blocked_reason: 'Kein API-Schlüssel hinterlegt.', blocked_code: 'key_missing', blocked_remedy: 'schluessel_ersetzen', blocked_hint: 'Schlüssel hinterlegen.' }))
    const start = vi.fn()
    render(<Harness start={start} />, { wrapper: Wrap })
    await userEvent.click(screen.getByRole('button', { name: 'Handlungsplan erzeugen' }))
    const dlg = await screen.findByTestId('transfer-preview')
    expect(dlg).toHaveTextContent('Kein API-Schlüssel hinterlegt.')
    expect(dlg).toHaveTextContent('Abhilfe: Schlüssel ersetzen')
    expect(screen.getByTestId('remedy-action')).toHaveAttribute('href', '/einrichtung#ki-anbieter')
    expect(screen.queryByTestId('consent-job')).not.toBeInTheDocument()
    expect(start).not.toHaveBeenCalled()
  })

  it('verlangt der Server beim Start eine Freigabe, erscheint die Vorschau statt eines Fehlers', async () => {
    mockServer(plan({ consent_required: false }, { consent_required: true, consent_valid: true }))
    const start = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(409, 'Freigabe nötig.', null, { code: 'consent_required' }))
      .mockResolvedValue(job)
    render(<Harness start={start} />, { wrapper: Wrap })
    await userEvent.click(screen.getByRole('button', { name: 'Handlungsplan erzeugen' }))
    expect(await screen.findByTestId('transfer-preview')).toBeInTheDocument()
    expect(start).toHaveBeenCalledTimes(1)
  })
})

describe('Anzeigehilfen', () => {
  it('Zielzeile und Kosten', () => {
    expect(targetLabel({ locality: 'local', kind_label: 'Ollama', profile_name: null, model: 'qwen3:4b' })).toBe('Lokal · Ollama · qwen3:4b')
    expect(targetLabel({ locality: 'external', profile_name: 'OpenAI', model: 'm1' })).toBe('Extern · OpenAI · m1')
    expect(targetLabel({ locality: null, model: null })).toBe('Keine Text-KI zugeordnet')
    expect(costLabel({ basis: 'lokal', currency: null, expected: null, max: null })).toBe('lokal, keine API-Gebühr')
    expect(costLabel({ basis: 'nicht_verfuegbar', currency: null, expected: null, max: null })).toMatch(/unbekannt/)
    expect(costLabel({ basis: 'geschaetzt', currency: 'EUR', expected: '0.0100', max: '0.0300' })).toBe(
      'ca. 0.0100 EUR (höchstens 0.0300 EUR, Schätzung)',
    )
  })

  it('Auftragshilfen', () => {
    expect(isAiJobKind('bible')).toBe(true)
    expect(isAiJobKind('transcribe')).toBe(false)
    expect(userParams({ params: { version_id: 'v', _textai: { x: 1 } } })).toEqual({ version_id: 'v' })
    // Steuerangaben des Soundstudios gehören nicht zum Freigabeumfang
    expect(userParams({ params: { version_id: 'v', only_missing: true, sound_plan_id: 'p', sound_method: 'ai' } })).toEqual({
      version_id: 'v',
      only_missing: true,
    })
    expect(isAiJobKind('sound_design')).toBe(true)
    expect(isAiJob({ kind: 'sound_design', params: { sound_method: 'ai' } })).toBe(true)
    expect(isAiJob({ kind: 'sound_design', params: { sound_method: 'directions' } })).toBe(false)
    expect(isAiJob({ kind: 'sound_search', params: {} })).toBe(false)
    expect(apiCode(new ApiError(409, 'x', null, { code: 'budget' }))).toBe('budget')
    expect(apiCode(new Error('x'))).toBeNull()
  })
})
