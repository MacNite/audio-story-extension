import { useMutation, useQueryClient } from '@tanstack/react-query'
import { KeyRound, LogOut } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { rememberCsrf } from '../../api/client'
import { authApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import type { Me } from '../../api/types'
import { Logo } from '../../components/layout/Logo'
import { Button } from '../../components/ui/Button'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { Field, Input } from '../../components/ui/Field'

/**
 * Neues Konto oder von der Administration zurückgesetztes Passwort: Vor allem anderen muss ein eigenes
 * Passwort festgelegt werden. Der Server lässt bis dahin nur Anmeldung und Passwortwechsel zu.
 */
export function ForcePasswordChange({ me }: { me: Me }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [repeat, setRepeat] = useState('')
  const change = useMutation({
    mutationFn: () => authApi.changePassword(current, next),
    onSuccess: (res) => {
      rememberCsrf(res.csrf_token)
      qc.setQueryData<Me>(qk.me, { ...me, csrf_token: res.csrf_token, must_change_password: false })
    },
  })
  const logout = useMutation({
    mutationFn: authApi.logout,
    onSettled: () => {
      qc.clear()
      navigate('/anmelden', { replace: true })
    },
  })
  const tooShort = next.length > 0 && next.length < 10
  const mismatch = repeat.length > 0 && next !== repeat
  const same = next.length > 0 && next === current
  const valid = !!current && next.length >= 10 && next === repeat && !same
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (valid) change.mutate()
  }
  return (
    <main className="flex min-h-dvh items-center justify-center px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex flex-col items-center text-center">
          <Logo className="size-12" />
          <h1 className="mt-4 font-display text-2xl font-semibold">Eigenes Passwort festlegen</h1>
          <p className="mt-2 text-sm text-muted">
            Hallo {me.username}! Dein Passwort wurde von der Administration vergeben. Bitte lege jetzt ein eigenes fest – erst
            danach geht es weiter.
          </p>
        </div>
        <form onSubmit={submit} className="hw-card space-y-4 p-6" aria-label="Eigenes Passwort festlegen">
          <Field label="Bisheriges Passwort">
            {({ id }) => (
              <Input id={id} type="password" autoComplete="current-password" autoFocus value={current} onChange={(e) => setCurrent(e.target.value)} />
            )}
          </Field>
          <Field
            label="Neues Passwort"
            help="Mindestens 10 Zeichen."
            error={tooShort ? 'Zu kurz.' : same ? 'Muss sich vom bisherigen unterscheiden.' : null}
          >
            {({ id, describedBy }) => (
              <Input id={id} type="password" autoComplete="new-password" aria-describedby={describedBy} value={next} onChange={(e) => setNext(e.target.value)} />
            )}
          </Field>
          <Field label="Neues Passwort wiederholen" error={mismatch ? 'Stimmt nicht überein.' : null}>
            {({ id, describedBy }) => (
              <Input id={id} type="password" autoComplete="new-password" aria-describedby={describedBy} value={repeat} onChange={(e) => setRepeat(e.target.value)} />
            )}
          </Field>
          {change.error ? <ErrorBox error={change.error} compact /> : null}
          <Button type="submit" variant="primary" size="lg" className="w-full" loading={change.isPending} disabled={!valid} icon={<KeyRound className="size-4" aria-hidden />}>
            Passwort speichern
          </Button>
        </form>
        <div className="mt-4 flex justify-center">
          <Button variant="ghost" size="sm" icon={<LogOut className="size-4" aria-hidden />} loading={logout.isPending} onClick={() => logout.mutate()}>
            Abmelden
          </Button>
        </div>
      </div>
    </main>
  )
}
