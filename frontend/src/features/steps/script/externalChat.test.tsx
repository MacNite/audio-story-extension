import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import { setFetch } from '../../../api/client'
import type { ScriptBlock, ScriptVersionDetail } from '../../../api/types'
import { ToastProvider } from '../../../components/ui/Toast'
import { ExternalChatDialog } from './ExternalChatDialog'
import { importSummary, missingScenes } from './externalChatLogic'

function block(scene_id: string): ScriptBlock {
  return {
    id: `b-${scene_id}`,
    stable_id: `b-${scene_id}`,
    chapter_id: 'c1',
    position: 10,
    scene_id,
    role_id: null,
    voice_id: null,
    text: 'Text',
    direction: '',
    pause_ms: 400,
    sfx: [],
    music: null,
    manual: false,
    origin: 'external',
    words: 1,
    has_bracket_direction: false,
  }
}

const version = {
  id: 'v1',
  outline: {
    title: 'T',
    chapters: [
      {
        title: 'Anfang',
        summary: '',
        scenes: [
          { id: 'k1s1', summary: 'a', roles: [], target_words: 100 },
          { id: 'k1s2', summary: 'b', roles: [], target_words: 100 },
        ],
      },
    ],
  },
  blocks: [block('k1s1')],
} as unknown as ScriptVersionDetail

describe('externalChatLogic', () => {
  it('listet ungeschriebene Szenen eines Kapitels', () => {
    expect(missingScenes(version, 0)).toEqual(['k1s2'])
    expect(missingScenes(version, 5)).toEqual([])
  })

  it('fasst das Ergebnis verständlich zusammen', () => {
    expect(importSummary({ ok: true, task: 'chapter', written: ['k1s1'], skipped: ['k1s2'], missing: [] })).toBe(
      '1 Szene übernommen · 1 schon vorhanden und übersprungen (k1s2).',
    )
    expect(importSummary({ ok: true, task: 'outline', chapters: 2 })).toBe('Handlungsplan mit 2 Kapiteln übernommen.')
  })
})

describe('ExternalChatDialog', () => {
  afterEach(() => setFetch((i, init) => fetch(i, init)))

  it('erstellt erst nach Bestätigung ein Paket und zeigt Prüffehler mit Korrektur-Prompt', async () => {
    const calls: { url: string; body: unknown }[] = []
    setFetch(async (url, init) => {
      const body = init?.body ? JSON.parse(String(init.body)) : null
      calls.push({ url, body })
      if (url.includes('/external-chat/tasks'))
        return new Response(
          JSON.stringify({ tasks: [{ id: 'chapter', label: 'Szenen', categories: ['Skripttext der Fortsetzung'] }] }),
          { status: 200 },
        )
      if (url.includes('/external/export'))
        return new Response(
          JSON.stringify({ task: 'chapter', filename: 'hoerwerk-v1-kapitel-1.md', markdown: '# Paket', categories: [], scene_ids: ['k1s2'] }),
          { status: 200 },
        )
      if (url.includes('/external/import'))
        return new Response(JSON.stringify({ ok: false, problems: ['Block 0: unbekannte Rolle'], correction_prompt: 'Bitte korrigieren' }), {
          status: 200,
        })
      return new Response('{}', { status: 200 })
    })
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <ToastProvider>
          <ExternalChatDialog open onOpenChange={() => {}} projectId="p1" version={version} initialTask="chapter" />
        </ToastProvider>
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    expect(await screen.findByText('Skripttext der Fortsetzung')).toBeInTheDocument()
    expect(screen.getByText('Noch nicht geschrieben: k1s2')).toBeInTheDocument()
    const exportBtn = screen.getByTestId('external-export')
    expect(exportBtn).toBeDisabled()
    await user.click(screen.getByTestId('external-ack'))
    await user.click(exportBtn)
    expect(await screen.findByTestId('external-package-info')).toHaveTextContent('hoerwerk-v1-kapitel-1.md')
    const exp = calls.find((c) => c.url.includes('/external/export'))
    expect(exp?.body).toMatchObject({ task: 'chapter', chapter_index: 0, only_missing: true, ack: true })

    await user.click(screen.getByTestId('external-reply'))
    await user.paste('{"scenes": []}')
    await user.click(screen.getByTestId('external-import'))
    await waitFor(() => expect(screen.getByTestId('external-problems')).toHaveTextContent('Block 0: unbekannte Rolle'))
    expect(screen.getByText('Korrektur-Prompt kopieren')).toBeInTheDocument()
  })
})
