import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type * as Endpoints from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Role, Speaker, SpeakerOverview } from '../../../api/types'
import { ToastProvider } from '../../../components/ui/Toast'
import { SaveProvider } from '../../../hooks/useSave'
import { RolesSection } from './RolesSection'
import { filterSpeakers, speakerSummary } from './speakerLogic'

const h = vi.hoisted(() => ({ overview: vi.fn(), patchRole: vi.fn(), createRole: vi.fn() }))
vi.mock('../../../api/endpoints', async (orig) => {
  const real = await orig<typeof Endpoints>()
  return { ...real, speakerApi: { ...real.speakerApi, ...h } }
})
vi.mock('../../../components/textai/AiStart', () => ({ AiTargetLine: () => null }))
vi.mock('../../../components/textai/useAiStart', () => ({ useAiStart: () => ({ start: vi.fn(), isPending: false, dialog: null }) }))
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
)

const LONG = 'Eine sehr lange Quellenbezeichnung ohne jedes Ende – Teil 17 (ungekürzte Lesung).mp3'
const speakers = Array.from({ length: 20 }, (_, i) => ({
  id: `s${i + 1}`,
  name: `Sprecher ${i + 1}`,
  color: '#336699',
  source_name: i === 16 ? LONG : `Folge ${1 + (i % 3)}`,
})) as unknown as Speaker[]
const role = (id: string, name: string, speaker_ids: string[], extra: Partial<Role> = {}) =>
  ({ id, name, speaker_ids, confirmed: true, evidence: [], description: '', kind: 'character', color: '#000000', confidence: null, ...extra }) as unknown as Role

let server: Role[] = []
function Harness({ list }: { list: Speaker[] }) {
  const q = useQuery({ queryKey: qk.speakers('p'), queryFn: h.overview as () => Promise<SpeakerOverview> })
  return q.data ? <RolesSection projectId="p" roles={q.data.roles} speakers={list} suggestJob={null} /> : null
}
let qc: QueryClient
async function show(list = speakers) {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const r = render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <SaveProvider>
          <Harness list={list} />
        </SaveProvider>
      </ToastProvider>
    </QueryClientProvider>,
  )
  await screen.findAllByTestId('role-card')
  return r
}
const card = (name: string) => within(screen.getAllByTestId('role-card').find((c) => c.dataset.roleName === name)!)
const toggle = (name: string) => card(name).getByTestId('speaker-picker-toggle')

beforeEach(() => {
  vi.clearAllMocks()
  server = [role('a', 'Lena', ['s1', 's2', 's3']), role('b', 'Kapitän', []), role('c', 'Ole', ['s4'], { confirmed: false })]
  h.overview.mockImplementation(async () => ({ roles: server, speakers }))
  h.patchRole.mockImplementation(async (id: string, body: Partial<Role>) => {
    server = server.map((r) => (r.id === id ? { ...r, ...body } : r))
    return server.find((r) => r.id === id)
  })
})

describe('Sprecherauswahl je Rolle', () => {
  it('ist eingeklappt und zeigt nur eine Kurzfassung', async () => {
    await show()
    for (const n of ['Lena', 'Kapitän', 'Ole']) expect(toggle(n)).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0)
    expect(toggle('Lena')).toHaveTextContent('Sprecher 1 · +2')
    expect(toggle('Kapitän')).toHaveTextContent('Keine Sprecher zugeordnet')
    expect(screen.queryByText(/Folge/)).toBeNull()
  })

  it('öffnet per Tastatur nur die gewünschte Rolle und bleibt bei Auswahl, Neuladen und Umordnen offen', async () => {
    await show()
    toggle('Kapitän').focus()
    await userEvent.keyboard('{Enter}')
    expect(toggle('Kapitän')).toHaveAttribute('aria-expanded', 'true')
    expect(toggle('Lena')).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(card('Kapitän').getByRole('checkbox', { name: /^Sprecher 5 / }))
    await userEvent.click(card('Kapitän').getByRole('checkbox', { name: /^Sprecher 6 / }))
    await waitFor(() => expect(server[1].speaker_ids).toEqual(['s5', 's6']))
    await userEvent.click(card('Kapitän').getByRole('checkbox', { name: /^Sprecher 5 / }))
    await waitFor(() => expect(server[1].speaker_ids).toEqual(['s6']))
    // Umordnen: „Kapitän“ wird zum offenen Vorschlag und rückt nach vorn
    server = [server[0], { ...server[1], confirmed: false }, server[2]]
    await qc.invalidateQueries()
    await waitFor(() => expect(card('Kapitän').getByText('Vorschlag übernehmen')).toBeInTheDocument())
    expect(toggle('Kapitän')).toHaveAttribute('aria-expanded', 'true')
    expect(toggle('Kapitän')).toHaveTextContent('Sprecher 6')
    await userEvent.click(toggle('Kapitän'))
    await qc.invalidateQueries()
    expect(toggle('Kapitän')).toHaveAttribute('aria-expanded', 'false')
  })

  it('überträgt schnelle Änderungen vollständig und bestätigt die Rolle dabei nie', async () => {
    let release: () => void = () => undefined
    const normal = h.patchRole.getMockImplementation()!
    h.patchRole.mockImplementationOnce(async (...a: Parameters<typeof normal>) => {
      await new Promise<void>((r) => (release = r))
      return normal(...a)
    })
    await show()
    await userEvent.click(toggle('Ole'))
    const box = (n: number) => card('Ole').getByRole('checkbox', { name: new RegExp(`^Sprecher ${n} `) })
    for (const n of [7, 8, 9]) fireEvent.click(box(n))
    // Solange die erste Anfrage läuft, geht keine zweite mit altem Stand hinaus
    await waitFor(() => expect(h.patchRole).toHaveBeenCalledTimes(1))
    expect(box(9)).toBeChecked()
    release()
    await waitFor(() => expect(server[2].speaker_ids).toEqual(['s4', 's7', 's8', 's9']))
    expect(server[2].confirmed).toBe(false)
    expect(h.patchRole.mock.calls.every(([, body]) => Object.keys(body as object).join() === 'speaker_ids')).toBe(true)
    expect(server[0].speaker_ids).toEqual(['s1', 's2', 's3'])
  })

  it('behält die Auswahl bei einem Speicherfehler und speichert sie auf Wunsch erneut', async () => {
    h.patchRole.mockRejectedValueOnce(new Error('kaputt'))
    await show()
    await userEvent.click(toggle('Kapitän'))
    await userEvent.click(card('Kapitän').getByRole('checkbox', { name: /^Sprecher 5 / }))
    const err = await card('Kapitän').findByTestId('role-speakers-error')
    expect(toggle('Kapitän')).toHaveTextContent('Sprecher 5')
    expect(toggle('Kapitän')).toHaveAttribute('aria-expanded', 'true')
    await userEvent.click(within(err).getByRole('button', { name: 'Erneut speichern' }))
    await waitFor(() => expect(server[1].speaker_ids).toEqual(['s5']))
    await waitFor(() => expect(card('Kapitän').queryByTestId('role-speakers-error')).toBeNull())
  })

  it('sucht nach Name und Quelle und kommt mit einer leeren Liste zurecht', async () => {
    const { unmount } = await show()
    await userEvent.click(toggle('Kapitän'))
    await userEvent.type(card('Kapitän').getByRole('searchbox', { name: 'Sprecher suchen' }), 'ungekürzte')
    expect(card('Kapitän').getAllByRole('checkbox')).toHaveLength(1)
    expect(card('Kapitän').getByRole('checkbox', { name: /Sprecher 17/ })).toBeInTheDocument()
    unmount()
    await show([])
    await userEvent.click(toggle('Kapitän'))
    expect(card('Kapitän').getByText('Noch keine Sprecher erkannt.')).toBeInTheDocument()
  })

  it('nutzt dieselbe Auswahl beim Anlegen einer Rolle', async () => {
    h.createRole.mockResolvedValue({})
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'Rolle anlegen' }))
    const dlg = within(await screen.findByRole('dialog'))
    await userEvent.type(dlg.getByLabelText('Name'), 'Greta')
    await userEvent.click(dlg.getByTestId('speaker-picker-toggle'))
    await userEvent.type(dlg.getByRole('searchbox'), 'sprecher 12{Enter}')
    expect(h.createRole).not.toHaveBeenCalled()
    await userEvent.click(dlg.getByRole('checkbox'))
    await userEvent.click(dlg.getByRole('button', { name: 'Rolle anlegen' }))
    await waitFor(() => expect(h.createRole).toHaveBeenCalledWith('p', expect.objectContaining({ name: 'Greta', speaker_ids: ['s12'] })))
  })

  it('fasst zusammen und filtert', () => {
    expect(speakerSummary([])).toBe('Keine Sprecher zugeordnet')
    expect(speakerSummary(['Anna'])).toBe('Anna')
    expect(speakerSummary(['Anna', 'Ben', 'Cleo'])).toBe('Anna · +2')
    expect(filterSpeakers(speakers, 'folge 2 sprecher 5')).toHaveLength(1)
    expect(filterSpeakers(speakers, ' ')).toHaveLength(20)
  })
})
