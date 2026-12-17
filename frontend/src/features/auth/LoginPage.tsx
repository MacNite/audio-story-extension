import { useMutation, useQueryClient } from '@tanstack/react-query'
import { LogIn } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { rememberCsrf } from '../../api/client'
import { authApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import { Logo } from '../../components/layout/Logo'
import { TestModeBanner } from '../../components/layout/TestModeBanner'
import { Button } from '../../components/ui/Button'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { Field, Input } from '../../components/ui/Field'
import { ThemeToggle } from '../../components/layout/ThemeToggle'

export function LoginPage() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const target = params.get('weiter')
  const safeTarget = target && target.startsWith('/') && !target.startsWith('//') && !target.startsWith('/anmelden') ? target : '/projekte'
  const login = useMutation({
    mutationFn: () => authApi.login(username.trim(), password),
    onSuccess: (me) => {
      rememberCsrf(me.csrf_token)
      qc.setQueryData(qk.me, me)
      navigate(safeTarget, { replace: true })
    },
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!username.trim() || !password) return
    login.mutate()
  }
  return (
    <div className="flex min-h-dvh flex-col">
      <TestModeBanner />
      <div className="flex justify-end p-3">
        <ThemeToggle />
      </div>
      <main className="flex flex-1 items-center justify-center px-4 pb-16">
        <div className="w-full max-w-sm">
          <div className="mb-8 flex flex-col items-center text-center">
            <Logo className="size-14" />
            <h1 className="mt-4 font-display text-3xl font-semibold">Hörwerk Studio</h1>
            <p className="mt-2 text-sm text-muted">Hörbücher und Hörspiele fortsetzen – mit eigenen Stimmen, selbst gehostet.</p>
          </div>
          <form onSubmit={submit} className="hw-card space-y-4 p-6" aria-label="Anmeldung">
            <Field label="Benutzername">
              {({ id }) => (
                <Input
                  id={id}
                  name="username"
                  autoComplete="username"
                  autoFocus
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  required
                />
              )}
            </Field>
            <Field label="Passwort">
              {({ id }) => (
                <Input
                  id={id}
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              )}
            </Field>
            {login.error ? <ErrorBox error={login.error} compact /> : null}
            <Button
              type="submit"
              variant="primary"
              size="lg"
              className="w-full"
              loading={login.isPending}
              icon={<LogIn className="size-4" aria-hidden />}
            >
              Anmelden
            </Button>
          </form>
          {target ? <p className="mt-4 text-center text-xs text-subtle">Nach der Anmeldung geht es dort weiter, wo du warst.</p> : null}
        </div>
      </main>
    </div>
  )
}
