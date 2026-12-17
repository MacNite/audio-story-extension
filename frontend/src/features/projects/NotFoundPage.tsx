import { Link } from 'react-router'
import { EmptyState } from '../../components/ui/EmptyState'

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-2xl p-6">
      <EmptyState
        title="Seite nicht gefunden"
        action={
          <Link to="/projekte" className="font-medium text-accent-text hover:underline">
            Zur Projektübersicht
          </Link>
        }
      >
        Diese Adresse gibt es nicht (mehr).
      </EmptyState>
    </div>
  )
}
