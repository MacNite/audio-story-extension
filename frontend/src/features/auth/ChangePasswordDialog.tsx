import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { rememberCsrf } from '../../api/client'
import { authApi } from '../../api/endpoints'
import { Button } from '../../components/ui/Button'
import { Dialog } from '../../components/ui/Dialog'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { Field, Input } from '../../components/ui/Field'
import { useToast } from '../../components/ui/Toast'

export function ChangePasswordDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [repeat, setRepeat] = useState('')
  const toast = useToast()
  const m = useMutation({
    mutationFn: () => authApi.changePassword(current, next),
    onSuccess: (res) => {
      // Die Sitzung wurde neu ausgestellt: neue CSRF-Kennung übernehmen
      rememberCsrf(res.csrf_token)
      toast.success('Passwort geändert', 'Alle anderen Geräte wurden abgemeldet.')
      setCurrent('')
      setNext('')
      setRepeat('')
      onOpenChange(false)
    },
  })
  const mismatch = repeat.length > 0 && next !== repeat
  const tooShort = next.length > 0 && next.length < 10
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Passwort ändern"
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Abbrechen
          </Button>
          <Button variant="primary" loading={m.isPending} disabled={!current || next.length < 10 || next !== repeat} onClick={() => m.mutate()}>
            Speichern
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-sm text-muted">Nach dem Speichern werden alle anderen angemeldeten Geräte abgemeldet. Dieses Gerät bleibt angemeldet.</p>
        <Field label="Aktuelles Passwort">
          {({ id }) => <Input id={id} type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />}
        </Field>
        <Field label="Neues Passwort" help="Mindestens 10 Zeichen." error={tooShort ? 'Zu kurz.' : null}>
          {({ id, describedBy }) => (
            <Input id={id} type="password" autoComplete="new-password" aria-describedby={describedBy} value={next} onChange={(e) => setNext(e.target.value)} />
          )}
        </Field>
        <Field label="Neues Passwort wiederholen" error={mismatch ? 'Stimmt nicht überein.' : null}>
          {({ id, describedBy }) => (
            <Input id={id} type="password" autoComplete="new-password" aria-describedby={describedBy} value={repeat} onChange={(e) => setRepeat(e.target.value)} />
          )}
        </Field>
        {m.error ? <ErrorBox error={m.error} compact /> : null}
      </div>
    </Dialog>
  )
}
