import { useQuery } from '@tanstack/react-query'
import { useEffect, type ReactNode } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router'
import { isApiError, rememberCsrf, setUnauthorizedHandler } from '../../api/client'
import { authApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { PageSpinner } from '../../components/ui/Spinner'
import { ForcePasswordChange } from './ForcePasswordChange'
import { useQueryClient } from '@tanstack/react-query'

export function loginPath(returnTo: string): string {
  const safe = returnTo.startsWith('/') && !returnTo.startsWith('//') && !returnTo.startsWith('/anmelden') ? returnTo : '/projekte'
  return `/anmelden?weiter=${encodeURIComponent(safe)}`
}

/** Leitet bei 401 (abgelaufene Sitzung) zur Anmeldung um und merkt sich die Rücksprungadresse. */
export function UnauthorizedRedirect() {
  const navigate = useNavigate()
  const location = useLocation()
  const qc = useQueryClient()
  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (window.location.pathname.startsWith('/anmelden')) return
      qc.removeQueries({ queryKey: qk.me })
      navigate(loginPath(window.location.pathname + window.location.search), { replace: true })
    })
    return () => setUnauthorizedHandler(null)
  }, [navigate, qc, location.key])
  return null
}

export function useMe() {
  return useQuery({
    queryKey: qk.me,
    queryFn: async () => {
      const me = await authApi.me()
      rememberCsrf(me.csrf_token)
      return me
    },
    retry: (count, err) => !isApiError(err, 401) && count < 2,
    staleTime: 5 * 60 * 1000,
  })
}

export function RequireAuth({ children }: { children: ReactNode }) {
  const location = useLocation()
  const me = useMe()
  if (me.isPending) return <PageSpinner label="Sitzung wird geprüft …" />
  if (me.error) {
    if (isApiError(me.error, 401)) return <Navigate to={loginPath(location.pathname + location.search)} replace />
    return (
      <div className="mx-auto max-w-lg p-6">
        <ErrorBox error={me.error} onRetry={() => void me.refetch()} />
      </div>
    )
  }
  if (me.data.must_change_password) return <ForcePasswordChange me={me.data} />
  return <>{children}</>
}

/** Nur für die Administration; andere sehen einen verständlichen Hinweis statt einer leeren Seite. */
export function RequireAdmin({ children }: { children: ReactNode }) {
  const me = useMe()
  if (!me.data) return null
  if (!me.data.is_admin) {
    return (
      <div className="mx-auto max-w-lg p-6">
        <div className="hw-card space-y-2 p-6">
          <h1 className="font-display text-xl font-semibold">Nur für die Administration</h1>
          <p className="text-sm text-muted">
            Diese Seite verwaltet den Server (Modelle, KI-Anbieter, Benutzer). Bitte wende dich an eine Person mit
            Administrationsrechten, wenn hier etwas geändert werden muss.
          </p>
        </div>
      </div>
    )
  }
  return <>{children}</>
}
