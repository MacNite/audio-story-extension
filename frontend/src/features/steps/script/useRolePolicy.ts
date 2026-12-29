import { useQuery } from '@tanstack/react-query'
import { scriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { RolePolicySummary } from '../../../api/types'

/** Rollenvorgabe des Projekts (teilt sich die Abfrage mit der Fassungsliste). */
export function useRolePolicy(projectId: string): RolePolicySummary | undefined {
  return useQuery({ queryKey: qk.scriptList(projectId), queryFn: () => scriptApi.list(projectId) }).data?.role_policy
}
