import { useQuery } from '@tanstack/react-query'
import { FlaskConical } from 'lucide-react'
import { systemApi } from '../../api/endpoints'
import { qk } from '../../api/keys'

/** Unübersehbarer Hinweis auf jeder Seite (auch Login), solange der Testmodus aktiv ist. */
export function TestModeBanner() {
  const { data } = useQuery({
    queryKey: qk.publicStatus,
    queryFn: systemApi.publicStatus,
    staleTime: 60_000,
    refetchInterval: 120_000,
    retry: 2,
  })
  if (!data?.test_mode) return null
  return (
    <div
      role="status"
      data-testid="test-mode-banner"
      className="sticky top-0 z-40 flex items-center justify-center gap-2 bg-banner px-3 py-1.5 text-center text-[0.8rem] font-bold tracking-wide text-banner-fg [background-image:repeating-linear-gradient(135deg,transparent_0_14px,rgb(0_0_0/0.07)_14px_28px)]"
    >
      <FlaskConical className="size-4 shrink-0" aria-hidden />
      <span>TESTMODUS – deterministische Test-Engines, keine echten KI-Modelle</span>
    </div>
  )
}
