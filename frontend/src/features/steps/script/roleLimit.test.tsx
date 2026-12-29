import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type * as Endpoints from '../../../api/endpoints'
import type { Role, RolePolicySummary, ScriptVersionDetail } from '../../../api/types'
import { SaveProvider } from '../../../hooks/useSave'
import { NewVersionForm } from './NewVersionForm'
import { RoleLimitCard, RoleLimitNote, VersionRolesEditor } from './RoleLimit'
import { approvalBlockers, versionRoles } from './scriptLogic'

const h = vi.hoisted(() => ({ patchProject: vi.fn(), list: vi.fn(), create: vi.fn(), patch: vi.fn() }))
vi.mock('../../../api/endpoints', async (orig) => {
  const real = await orig<typeof Endpoints>()
  return {
    ...real,
    projectApi: { ...real.projectApi, patch: h.patchProject },
    scriptApi: { ...real.scriptApi, list: h.list, create: h.create, patch: h.patch },
  }
})

const policy = (extra: Partial<RolePolicySummary> = {}): RolePolicySummary => ({
  existing_roles_only: true,
  allowed: [
    { id: 'a', name: 'Lena', kind: 'character' },
    { id: 'e', name: 'Erzähler', kind: 'narrator' },
  ],
  unconfirmed: 1,
  blocker: null,
  ...extra,
})
const roles = [
  { id: 'a', name: 'Lena' },
  { id: 'e', name: 'Erzähler' },
  { id: 'c', name: 'Offen' },
] as Role[]
const draft = (names?: string[]) => ({ id: 'v', settings: { roles: names }, mode: 'template', status: 'draft' }) as unknown as ScriptVersionDetail

const show = (ui: ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <SaveProvider>{ui}</SaveProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )

beforeEach(() => {
  vi.clearAllMocks()
  h.patchProject.mockResolvedValue({ existing_roles_only: true })
  h.create.mockResolvedValue({ id: 'v' })
  h.patch.mockResolvedValue({})
  h.list.mockResolvedValue({ versions: [], draft_id: null, approved_ids: [], role_policy: policy() })
})

describe('Nur vorhandene Rollen verwenden', () => {
  it('schaltet die Projekteinstellung um und nennt die zugelassenen Rollen', async () => {
    show(<RoleLimitCard projectId="p" saved={false} policy={policy({ existing_roles_only: false })} />)
    expect(screen.getByText(/Sie erfindet keine zusätzlichen Figuren oder Sprecherrollen/)).toBeInTheDocument()
    expect(screen.getByTestId('role-limit-roles')).toHaveTextContent('2 bestätigte Rollen · 1 unbestätigt')
    await userEvent.click(screen.getByRole('switch', { name: 'Nur vorhandene Rollen verwenden' }))
    expect(h.patchProject).toHaveBeenCalledWith('p', { existing_roles_only: true })
  })

  it('zeigt eine Blockade mit Link zu Schritt 3', () => {
    show(<RoleLimitCard projectId="p" saved policy={policy({ allowed: [], blocker: { message: 'Es gibt keine bestätigte Rolle.', hint: 'Bestätige Rollen.' } })} />)
    const b = screen.getByTestId('role-limit-blocker')
    expect(b).toHaveTextContent('Es gibt keine bestätigte Rolle.')
    expect(within(b).getByRole('link')).toHaveAttribute('href', '/projekte/p/schritt/sprecher')
  })

  it('weist in Dialogen auf die Teilmenge der Fassung hin – nur wenn eingeschränkt', async () => {
    const { unmount } = show(<RoleLimitNote projectId="p" version={draft(['Lena'])} />)
    expect(await screen.findByTestId('role-limit-note')).toHaveTextContent('Nur vorhandene Rollen: Lena.')
    unmount()
    h.list.mockResolvedValue({ versions: [], role_policy: policy({ existing_roles_only: false }) })
    show(<RoleLimitNote projectId="p" />)
    await waitFor(() => expect(h.list).toHaveBeenCalledTimes(2))
    expect(screen.queryByTestId('role-limit-note')).toBeNull()
  })

  it('bietet für neue Fassungen nur bestätigte Rollen an und schickt die Teilmenge', async () => {
    show(<NewVersionForm projectId="p" roles={roles} policy={policy()} onCreated={vi.fn()} />)
    const box = within(screen.getByTestId('template-roles'))
    expect(box.getAllByRole('checkbox')).toHaveLength(2)
    await userEvent.click(box.getByRole('checkbox', { name: 'Erzähler' }))
    await userEvent.click(screen.getByRole('button', { name: 'Fassung anlegen' }))
    await waitFor(() => expect(h.create).toHaveBeenCalled())
    expect(h.create.mock.calls[0][1].settings.roles).toEqual(['Lena'])
  })

  it('lässt ohne Einschränkung alle Rollen wie bisher zu', async () => {
    show(<NewVersionForm projectId="p" roles={roles} policy={policy({ existing_roles_only: false })} onCreated={vi.fn()} />)
    await userEvent.click(screen.getByRole('button', { name: 'Fassung anlegen' }))
    await waitFor(() => expect(h.create).toHaveBeenCalled())
    expect(h.create.mock.calls[0][1].settings.roles).toEqual(['Lena', 'Erzähler', 'Offen'])
  })

  it('meldet im Entwurf Rollen, die nicht mehr zugelassen sind, und speichert die neue Auswahl', async () => {
    show(<VersionRolesEditor projectId="p" version={draft(['Lena', 'Offen'])} roles={roles} policy={policy()} />)
    expect(screen.getByTestId('version-roles-dropped')).toHaveTextContent('Offen')
    await userEvent.click(screen.getByRole('checkbox', { name: 'Erzähler' }))
    await waitFor(() => expect(h.patch).toHaveBeenCalledWith('v', { settings: { roles: [] } })) // beide = alle
  })

  it('rechnet Auswahl und Freigabehindernisse', () => {
    expect(versionRoles(policy(), [])).toEqual({ selected: ['Lena', 'Erzähler'], dropped: [], all: true })
    expect(versionRoles(policy(), ['lena', 'Greta'])).toEqual({ selected: ['Lena'], dropped: ['Greta'], all: false })
    const v = { status: 'draft', blocks: [{ text: 'Hallo' }], stats: { missing_casting: {} }, approval_problems: [{ reason: 'role_conflict', message: 'Greta ist nicht zugelassen.' }] }
    expect(approvalBlockers(v as unknown as ScriptVersionDetail, new Map())).toEqual(['Greta ist nicht zugelassen.'])
  })
})
