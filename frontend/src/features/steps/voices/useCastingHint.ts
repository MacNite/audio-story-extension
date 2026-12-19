import { useQuery } from '@tanstack/react-query'
import { castingApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { CastingOverview } from '../../../api/types'
import { castingHint } from './castingLogic'

/** Kompakter Besetzungsstand für Hinweise in Skript und Bibel (leer, wenn alles besetzt ist). */
export function useCastingHint(projectId: string): { hint: string; overview: CastingOverview | undefined } {
  const q = useQuery({ queryKey: qk.casting(projectId), queryFn: () => castingApi.overview(projectId) })
  return { hint: q.data ? castingHint(q.data) : '', overview: q.data }
}
