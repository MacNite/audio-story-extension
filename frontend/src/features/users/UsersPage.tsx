import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Ban, Globe2, KeyRound, MoreHorizontal, Pencil, Plus, ShieldCheck, ShieldOff, Sparkles, Trash2, UserCheck, UserPlus, UsersRound } from 'lucide-react'
import { useState } from 'react'
import { errorMessage } from '../../api/client'
import { userApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import type { UserAccount } from '../../api/types'
import { Badge } from '../../components/ui/Badge'
import { Button, IconButton } from '../../components/ui/Button'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { Dialog } from '../../components/ui/Dialog'
import { EmptyState } from '../../components/ui/EmptyState'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Segmented, Select } from '../../components/ui/Field'
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from '../../components/ui/Menu'
import { PageSpinner } from '../../components/ui/Spinner'
import { useToast } from '../../components/ui/Toast'
import { formatRelative, plural } from '../../lib/format'
import { generatePassword, roleLabel, USERNAME_RE } from './userLogic'

type Role = 'user' | 'admin'
const ROLE_OPTIONS: { value: Role; label: string }[] = [
  { value: 'user', label: 'Bearbeitung' },
  { value: 'admin', label: 'Administration' },
]

function PasswordField({ value, onChange, label = 'Startpasswort' }: { value: string; onChange: (v: string) => void; label?: string }) {
  const tooShort = value.length > 0 && value.length < 10
  return (
    <Field label={label} help="Mindestens 10 Zeichen. Gib es der Person auf sicherem Weg weiter." error={tooShort ? 'Zu kurz.' : null}>
      {({ id, describedBy }) => (
        <div className="flex gap-2">
          <Input
            id={id}
            aria-describedby={describedBy}
            value={value}
            autoComplete="new-password"
            spellCheck={false}
            className="font-mono"
            onChange={(e) => onChange(e.target.value)}
          />
          <Button variant="secondary" onClick={() => onChange(generatePassword())}>
            Erzeugen
          </Button>
        </div>
      )}
    </Field>
  )
}

function CreateUserDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState(generatePassword)
  const [role, setRole] = useState<Role>('user')
  const [externalAi, setExternalAi] = useState(false)
  const [onlineSound, setOnlineSound] = useState(false)
  const [mustChange, setMustChange] = useState(true)
  const nameInvalid = username.length > 0 && !USERNAME_RE.test(username.trim())
  const reset = () => {
    setUsername('')
    setPassword(generatePassword())
    setRole('user')
    setExternalAi(false)
    setOnlineSound(false)
    setMustChange(true)
  }
  const m = useMutation({
    mutationFn: () =>
      userApi.create({
        username: username.trim(),
        password,
        is_admin: role === 'admin',
        allow_external_ai: role === 'admin' || externalAi,
        allow_online_sound: role === 'admin' || onlineSound,
        must_change_password: mustChange,
      }),
    onSuccess: (u) => {
      void qc.invalidateQueries({ queryKey: qk.users })
      toast.success(`Konto „${u.username}“ angelegt`, mustChange ? 'Beim ersten Anmelden muss ein eigenes Passwort gewählt werden.' : undefined)
      reset()
      onOpenChange(false)
    },
  })
  const valid = USERNAME_RE.test(username.trim()) && password.length >= 10
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Benutzer anlegen"
      description="Das Konto kann sich sofort mit Benutzername und Startpasswort anmelden."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Abbrechen
          </Button>
          <Button variant="primary" type="submit" form="create-user" loading={m.isPending} disabled={!valid}>
            Anlegen
          </Button>
        </>
      }
    >
      <form
        id="create-user"
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (valid) m.mutate()
        }}
      >
        <Field label="Benutzername" help="2–80 Zeichen: Buchstaben, Ziffern, Punkt, Bindestrich, Unterstrich, @." error={nameInvalid ? 'Enthält nicht erlaubte Zeichen.' : null}>
          {({ id, describedBy }) => (
            <Input id={id} aria-describedby={describedBy} value={username} maxLength={80} autoFocus autoComplete="off" onChange={(e) => setUsername(e.target.value)} />
          )}
        </Field>
        <PasswordField value={password} onChange={setPassword} />
        <div className="space-y-1.5">
          <span className="hw-label">Rolle</span>
          <Segmented label="Rolle" value={role} options={ROLE_OPTIONS} onChange={setRole} />
          <p className="text-sm text-muted">{roleHelp(role)}</p>
        </div>
        <Checkbox
          checked={role === 'admin' || externalAi}
          disabled={role === 'admin'}
          onCheckedChange={setExternalAi}
          label="Darf Übertragungen an externe Text-KI (z. B. ChatGPT) freigeben – verursacht Kosten über euren API-Schlüssel"
        />
        <Checkbox
          checked={role === 'admin' || onlineSound}
          disabled={role === 'admin'}
          onCheckedChange={setOnlineSound}
          label="Darf Online-Geräuschsuchen (Freesound, Openverse) für Projekte freigeben – überträgt nur englische Suchbegriffe"
        />
        <Checkbox checked={mustChange} onCheckedChange={setMustChange} label="Beim ersten Anmelden ein eigenes Passwort festlegen (empfohlen)" />
        {m.error ? <ErrorBox error={m.error} compact /> : null}
      </form>
    </Dialog>
  )
}

function roleHelp(role: Role): string {
  return role === 'admin'
    ? 'Verwaltet Benutzer, Modelle, KI-Anbieter und Kosten. Sieht wie alle anderen nur eigene und geteilte Projekte.'
    : 'Arbeitet an eigenen und geteilten Projekten. Keine Einrichtung, keine Benutzerverwaltung.'
}

function RenameDialog({ user, onClose }: { user: UserAccount; onClose: () => void }) {
  const qc = useQueryClient()
  const [name, setName] = useState(user.username)
  const valid = USERNAME_RE.test(name.trim())
  const m = useMutation({
    mutationFn: () => userApi.patch(user.id, { username: name.trim() }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.users })
      void qc.invalidateQueries({ queryKey: qk.me })
      onClose()
    },
  })
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Benutzer umbenennen"
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!valid} onClick={() => m.mutate()}>
            Speichern
          </Button>
        </>
      }
    >
      <Field label="Benutzername" help="Gilt ab der nächsten Anmeldung.">
        {({ id, describedBy }) => <Input id={id} aria-describedby={describedBy} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />}
      </Field>
      {m.error ? <ErrorBox error={m.error} compact className="mt-3" /> : null}
    </Dialog>
  )
}

function ResetPasswordDialog({ user, onClose }: { user: UserAccount; onClose: () => void }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [password, setPassword] = useState(generatePassword)
  const m = useMutation({
    mutationFn: () => userApi.resetPassword(user.id, password, true),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.users })
      toast.success('Passwort zurückgesetzt', `„${user.username}“ wurde überall abgemeldet und muss beim Anmelden ein eigenes Passwort wählen.`)
      onClose()
    },
  })
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Passwort für „${user.username}“ zurücksetzen`}
      description="Das Konto wird auf allen Geräten abgemeldet und muss beim nächsten Anmelden ein eigenes Passwort festlegen."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={password.length < 10} onClick={() => m.mutate()}>
            Zurücksetzen
          </Button>
        </>
      }
    >
      <PasswordField value={password} onChange={setPassword} label="Neues Startpasswort" />
      {m.error ? <ErrorBox error={m.error} compact className="mt-3" /> : null}
    </Dialog>
  )
}

function DeleteUserDialog({ user, users, onClose }: { user: UserAccount; users: UserAccount[]; onClose: () => void }) {
  const qc = useQueryClient()
  const toast = useToast()
  const candidates = users.filter((u) => u.id !== user.id && !u.disabled)
  const self = candidates.find((u) => u.is_self)
  const [target, setTarget] = useState(self?.id ?? candidates[0]?.id ?? '')
  const needsTarget = user.projects_owned > 0
  return (
    <ConfirmDialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Konto „${user.username}“ löschen?`}
      confirmLabel="Konto löschen"
      danger
      confirmDisabled={needsTarget && !target}
      onConfirm={async () => {
        const res = await userApi.remove(user.id, needsTarget ? target : null)
        await qc.invalidateQueries({ queryKey: qk.users })
        await qc.invalidateQueries({ queryKey: qk.projects })
        toast.success(
          'Konto gelöscht',
          res.projects_transferred ? `${plural(res.projects_transferred, 'Projekt', 'Projekte')} an „${res.transferred_to}“ übertragen.` : undefined,
        )
        onClose()
      }}
    >
      <p>Das Konto wird sofort abgemeldet und kann sich nicht mehr anmelden. Das lässt sich nicht rückgängig machen.</p>
      {needsTarget ? (
        <div className="mt-3 space-y-2">
          <p>
            Dem Konto {user.projects_owned === 1 ? 'gehört ein Projekt' : `gehören ${user.projects_owned} Projekte`}. Wer soll{' '}
            {user.projects_owned === 1 ? 'es' : 'sie'} übernehmen? Private Projekte bleiben privat – dann nur für das neue Konto sichtbar.
          </p>
          <Field label="Projekte übertragen an">
            {({ id }) => (
              <Select id={id} value={target} onChange={(e) => setTarget(e.target.value)}>
                {candidates.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.username}
                    {u.is_self ? ' (du)' : ''}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <p className="text-sm text-muted">Alternativ das Konto nur sperren – dann bleibt alles erhalten.</p>
        </div>
      ) : null}
    </ConfirmDialog>
  )
}

function UserRow({
  user,
  onRename,
  onReset,
  onDelete,
}: {
  user: UserAccount
  onRename: (u: UserAccount) => void
  onReset: (u: UserAccount) => void
  onDelete: (u: UserAccount) => void
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const patch = useMutation({
    mutationFn: (body: Parameters<typeof userApi.patch>[1]) => userApi.patch(user.id, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.users }),
    onError: (err) => {
      const e = errorMessage(err)
      toast.error(e.message, e.hint)
    },
  })
  return (
    <li className="hw-card flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3" data-testid="user-row" aria-label={`Benutzer ${user.username}`}>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 font-semibold">
          <span className="truncate">{user.username}</span>
          {user.is_self ? <span className="text-sm font-normal text-muted">(du)</span> : null}
        </p>
        <div className="mt-1 flex flex-wrap gap-1.5">
          <Badge tone={user.is_admin ? 'accent' : 'neutral'} icon={user.is_admin ? <ShieldCheck className="size-3" aria-hidden /> : undefined}>
            {roleLabel(user.is_admin)}
          </Badge>
          {user.disabled ? (
            <Badge tone="danger" icon={<Ban className="size-3" aria-hidden />}>
              Gesperrt
            </Badge>
          ) : null}
          {user.must_change_password && !user.disabled ? <Badge tone="warning">Passwortwechsel offen</Badge> : null}
          {user.allow_external_ai ? (
            <Badge tone="info" icon={<Sparkles className="size-3" aria-hidden />} title="Darf Übertragungen an externe Text-KI freigeben">
              Externe Text-KI
            </Badge>
          ) : null}
          {user.allow_online_sound ? (
            <Badge tone="info" icon={<Globe2 className="size-3" aria-hidden />} title="Darf Online-Geräuschsuchen freigeben">
              Online-Geräuschsuche
            </Badge>
          ) : null}
        </div>
      </div>
      <dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-muted">
        <div>
          <dt className="sr-only">Projekte</dt>
          <dd>{plural(user.projects_owned, 'eigenes Projekt', 'eigene Projekte')}</dd>
        </div>
        <div>
          <dt className="sr-only">Letzte Anmeldung</dt>
          <dd>{user.last_login_at ? `angemeldet ${formatRelative(user.last_login_at)}` : 'noch nie angemeldet'}</dd>
        </div>
      </dl>
      <Menu>
        <MenuTrigger asChild>
          <IconButton label={`Aktionen für ${user.username}`} size="sm">
            <MoreHorizontal className="size-4" aria-hidden />
          </IconButton>
        </MenuTrigger>
        <MenuContent>
          <MenuItem icon={<Pencil className="size-4" aria-hidden />} onSelect={() => onRename(user)}>
            Umbenennen …
          </MenuItem>
          {!user.is_self ? (
            <MenuItem icon={<KeyRound className="size-4" aria-hidden />} onSelect={() => onReset(user)}>
              Passwort zurücksetzen …
            </MenuItem>
          ) : null}
          {!user.is_self ? (
            user.is_admin ? (
              <MenuItem icon={<ShieldOff className="size-4" aria-hidden />} onSelect={() => patch.mutate({ is_admin: false })}>
                Administrationsrechte entziehen
              </MenuItem>
            ) : (
              <MenuItem icon={<ShieldCheck className="size-4" aria-hidden />} onSelect={() => patch.mutate({ is_admin: true })}>
                Zur Administration machen
              </MenuItem>
            )
          ) : null}
          {!user.is_admin ? (
            <MenuItem icon={<Sparkles className="size-4" aria-hidden />} onSelect={() => patch.mutate({ allow_external_ai: !user.allow_external_ai })}>
              {user.allow_external_ai ? 'Externe Text-KI nicht mehr erlauben' : 'Externe Text-KI erlauben'}
            </MenuItem>
          ) : null}
          {!user.is_admin ? (
            <MenuItem icon={<Globe2 className="size-4" aria-hidden />} onSelect={() => patch.mutate({ allow_online_sound: !user.allow_online_sound })}>
              {user.allow_online_sound ? 'Online-Geräuschsuche nicht mehr erlauben' : 'Online-Geräuschsuche erlauben'}
            </MenuItem>
          ) : null}
          {!user.is_self ? (
            <>
              <MenuSeparator />
              {user.disabled ? (
                <MenuItem icon={<UserCheck className="size-4" aria-hidden />} onSelect={() => patch.mutate({ disabled: false })}>
                  Entsperren
                </MenuItem>
              ) : (
                <MenuItem icon={<Ban className="size-4" aria-hidden />} onSelect={() => patch.mutate({ disabled: true })}>
                  Sperren (sofort abmelden)
                </MenuItem>
              )}
              <MenuItem danger icon={<Trash2 className="size-4" aria-hidden />} onSelect={() => onDelete(user)}>
                Konto löschen …
              </MenuItem>
            </>
          ) : null}
        </MenuContent>
      </Menu>
    </li>
  )
}

export default function UsersPage() {
  const users = useQuery({ queryKey: qk.users, queryFn: userApi.list })
  const [createOpen, setCreateOpen] = useState(false)
  const [renaming, setRenaming] = useState<UserAccount | null>(null)
  const [resetting, setResetting] = useState<UserAccount | null>(null)
  const [deleting, setDeleting] = useState<UserAccount | null>(null)
  return (
    <div className="hw-scroll h-full overflow-y-auto">
      <main className="mx-auto max-w-5xl px-4 py-8 md:px-8">
        <div className="mb-6 flex flex-wrap items-end gap-4">
          <div className="flex-1">
            <p className="hw-eyebrow">Administration</p>
            <h1 className="mt-1 font-display text-3xl font-semibold md:text-4xl">Benutzer</h1>
            <p className="mt-2 max-w-2xl text-muted">
              Jedes Konto sieht seine eigenen Projekte und alle geteilten. Private Projekte bleiben auch für die Administration
              unsichtbar.
            </p>
          </div>
          <Button variant="primary" size="lg" icon={<UserPlus className="size-4" aria-hidden />} onClick={() => setCreateOpen(true)}>
            Benutzer anlegen
          </Button>
        </div>
        {users.isPending ? <PageSpinner label="Benutzer werden geladen …" /> : null}
        {users.error ? <ErrorBox error={users.error} onRetry={() => void users.refetch()} /> : null}
        {users.data && users.data.length <= 1 ? (
          <EmptyState
            className="mb-5"
            icon={<UsersRound className="size-10" aria-hidden />}
            title="Noch keine weiteren Benutzer"
            action={
              <Button variant="primary" icon={<Plus className="size-4" aria-hidden />} onClick={() => setCreateOpen(true)}>
                Ersten Benutzer anlegen
              </Button>
            }
          >
            Lege Konten für weitere Personen an. Sie können eigene Projekte privat halten oder mit allen teilen.
          </EmptyState>
        ) : null}
        {users.data ? (
          <ul className="space-y-3" aria-label="Benutzerkonten">
            {users.data.map((u) => (
              <UserRow key={u.id} user={u} onRename={setRenaming} onReset={setResetting} onDelete={setDeleting} />
            ))}
          </ul>
        ) : null}
      </main>
      <CreateUserDialog open={createOpen} onOpenChange={setCreateOpen} />
      {renaming ? <RenameDialog key={renaming.id} user={renaming} onClose={() => setRenaming(null)} /> : null}
      {resetting ? <ResetPasswordDialog key={resetting.id} user={resetting} onClose={() => setResetting(null)} /> : null}
      {deleting && users.data ? (
        <DeleteUserDialog key={deleting.id} user={deleting} users={users.data} onClose={() => setDeleting(null)} />
      ) : null}
    </div>
  )
}
