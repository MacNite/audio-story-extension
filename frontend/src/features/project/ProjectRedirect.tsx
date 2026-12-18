import { useQuery } from '@tanstack/react-query'
import { Navigate, useParams } from 'react-router'
import { projectApi } from '../../api/endpoints'
import { qk } from '../../api/keys'
import { ErrorBox } from '../../components/ui/ErrorBox'
import { PageSpinner } from '../../components/ui/Spinner'
import { stepPath } from './steps'

/** /projekte/:id → aktueller (erster nicht erledigter) Schritt */
export default function ProjectRedirect() {
  const { projectId = '' } = useParams()
  const steps = useQuery({ queryKey: qk.steps(projectId), queryFn: () => projectApi.steps(projectId) })
  if (steps.isPending) return <PageSpinner />
  if (steps.error) return <div className="p-6"><ErrorBox error={steps.error} onRetry={() => void steps.refetch()} /></div>
  const cur = steps.data.find((s) => !['fertig', 'freigegeben', 'optional'].includes(s.status)) ?? steps.data[steps.data.length - 1]
  return <Navigate to={stepPath(projectId, cur?.n ?? 1)} replace />
}
