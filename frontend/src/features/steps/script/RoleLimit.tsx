import { useQueryClient } from '@tanstack/react-query'
import { ShieldCheck, UsersRound } from 'lucide-react'
import { Link } from 'react-router'
import { scriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Role, RolePolicySummary, ScriptVersionDetail } from '../../../api/types'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Switch } from '../../../components/ui/Field'
import { useProjectSetting } from '../../../hooks/useProjectSetting'
import { useSave, useSaveError } from '../../../hooks/useSave'
import { stepPath } from '../../project/steps'
import { versionRoles } from './scriptLogic'
import { useRolePolicy } from './useRolePolicy'

function Step3Link({ projectId, children }: { projectId: string; children: string }) {
  return (
    <Link className="font-medium text-accent-text underline" to={stepPath(projectId, 3)}>
      {children}
    </Link>
  )
}

/** Projekt-Schalter „Nur vorhandene Rollen verwenden“ – gilt für Serienbibel, Handlungsplan, Szenen und externen Chat. */
export function RoleLimitCard({ projectId, saved, policy }: { projectId: string; saved: boolean; policy: RolePolicySummary }) {
  const setting = useProjectSetting(projectId, 'existing_roles_only', saved)
  const n = policy.allowed.length
  return (
    <section className="hw-card space-y-2.5 p-4" aria-label="Rollenvorgabe" data-testid="role-limit" data-active={setting.value || undefined}>
      <Switch label="Nur vorhandene Rollen verwenden" checked={setting.value} disabled={setting.saving} onCheckedChange={(v) => void setting.change(v)} />
      <p className="text-sm text-muted">
        Die KI verwendet ausschließlich die in Schritt 3 vorhandenen bestätigten Rollen. Sie erfindet keine zusätzlichen Figuren oder Sprecherrollen.
      </p>
      {setting.error ? <ErrorBox message={setting.error.message} hint={setting.error.hint} compact /> : null}
      <details className="text-sm" data-testid="role-limit-roles">
        <summary className="cursor-pointer font-medium">
          {n === 1 ? '1 bestätigte Rolle' : `${n} bestätigte Rollen`}
          {policy.unconfirmed ? <span className="font-normal text-muted"> · {policy.unconfirmed} unbestätigt (nicht zugelassen)</span> : null}
        </summary>
        <ul className="mt-1.5 flex flex-wrap gap-1.5">
          {policy.allowed.map((r) => (
            <li key={r.id} className="rounded-full border border-line bg-surface-2 px-2.5 py-0.5 text-xs [overflow-wrap:anywhere]">
              {r.name}
              {r.kind === 'narrator' ? ' (Erzähler)' : ''}
            </li>
          ))}
        </ul>
        <p className="mt-1.5">
          <Step3Link projectId={projectId}>Rollen in Schritt 3 ansehen</Step3Link>
        </p>
      </details>
      <details className="text-sm text-muted">
        <summary className="cursor-pointer">Was passiert beim Umschalten?</summary>
        <ul className="mt-1.5 list-disc space-y-1 pl-5">
          <li>Freigegebene Fassungen und Produktionen bleiben unverändert.</li>
          <li>Eine vorhandene Serienbibel und offene Entwürfe gelten als veraltet und sollten neu erzeugt werden.</li>
          <li>Laufende KI-Aufträge mit der alten Vorgabe werden nicht übernommen – starte sie danach neu.</li>
        </ul>
      </details>
      {setting.value && policy.existing_roles_only && policy.blocker ? (
        <Notice tone="danger" title={policy.blocker.message} testId="role-limit-blocker" action={<Step3Link projectId={projectId}>Zu Schritt 3</Step3Link>}>
          {policy.blocker.hint}
        </Notice>
      ) : null}
    </section>
  )
}

/** Hinweis in Dialogen und Formularen, die Text erzeugen oder übernehmen. Ohne Einschränkung unsichtbar. */
export function RoleLimitNote({ projectId, version }: { projectId: string; version?: ScriptVersionDetail }) {
  const policy = useRolePolicy(projectId)
  if (!policy?.existing_roles_only) return null
  const names = versionRoles(policy, version?.settings.roles).selected
  return (
    <div className="flex items-start gap-2 rounded-xl border border-info/35 bg-info-soft px-3 py-2 text-sm" data-testid="role-limit-note">
      <ShieldCheck className="mt-0.5 size-4 shrink-0 text-info" aria-hidden />
      <p className="min-w-0 [overflow-wrap:anywhere]">
        <strong>Nur vorhandene Rollen:</strong> {names.length ? names.join(', ') : 'keine bestätigte Rolle vorhanden'}. Andere Figuren werden abgelehnt.
      </p>
    </div>
  )
}

/** Rollenauswahl eines Entwurfs nachträglich ändern. Keine Auswahl heißt: alle zulässigen Rollen. */
export function VersionRolesEditor({ projectId, version, roles, policy }: { projectId: string; version: ScriptVersionDetail; roles: Role[]; policy: RolePolicySummary }) {
  const qc = useQueryClient()
  const save = useSave()
  const key = `version-roles:${version.id}`
  const error = useSaveError(key)
  const strict = policy.existing_roles_only
  const names = strict ? policy.allowed.map((r) => r.name) : roles.map((r) => r.name)
  const { selected, dropped, all } = versionRoles({ ...policy, allowed: names.map((name) => ({ id: name, name, kind: 'character' })) }, version.settings.roles)
  const busy = save.running > 0
  const set = (next: string[]) =>
    void save.run(key, async () => {
      await scriptApi.patch(version.id, { settings: { roles: next.length === names.length ? [] : next } })
      await qc.invalidateQueries({ queryKey: qk.scriptVersion(projectId, version.id) })
      void qc.invalidateQueries({ queryKey: qk.scriptList(projectId) })
    })
  if (!names.length) return null
  return (
    <details className="rounded-xl border border-line bg-surface-1 text-sm" open={dropped.length > 0 || undefined} data-testid="version-roles">
      <summary className="flex cursor-pointer items-center gap-2 px-4 py-3 font-semibold">
        <UsersRound className="size-4 text-accent-text" aria-hidden /> Rollen dieser Fassung
        <span className="truncate font-normal text-muted">– {all ? `alle (${names.length})` : selected.join(', ') || 'keine zulässige'}</span>
      </summary>
      <div className="space-y-2 border-t border-line px-4 py-3">
        <p className="text-muted">
          {strict
            ? 'Nur die ausgewählten Rollen dürfen in neuen Szenen vorkommen. Ohne Auswahl sind alle bestätigten Rollen zugelassen.'
            : 'Diese Rollen sollen in neuen Szenen vorkommen. Die KI darf weitere Figuren vorschlagen.'}
        </p>
        {dropped.length ? (
          <Notice tone="warning" title="Auswahl passt nicht mehr" testId="version-roles-dropped">
            Nicht (mehr) als bestätigte Rolle vorhanden: {dropped.join(', ')}. Wähle neu, damit die KI wieder schreiben kann.
          </Notice>
        ) : null}
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {names.map((n) => (
            <Checkbox
              key={n}
              checked={selected.includes(n)}
              disabled={busy}
              onCheckedChange={(v) => set(v ? names.filter((x) => x === n || selected.includes(x)) : selected.filter((x) => x !== n))}
              label={n}
            />
          ))}
        </div>
        {error ? <ErrorBox message={error.message} hint={error.hint} compact /> : null}
      </div>
    </details>
  )
}
