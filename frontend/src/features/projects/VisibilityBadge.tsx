import { Lock, UsersRound } from 'lucide-react'
import type { Project } from '../../api/types'
import { Badge } from '../../components/ui/Badge'

/** Privat (nur Eigentümer) oder geteilt (alle Benutzer); bei fremden Projekten mit Eigentümer. */
export function VisibilityBadge({ project }: { project: Project }) {
  const owner = project.owner && !project.is_owner ? ` · von ${project.owner.username}` : ''
  return project.visibility === 'private' ? (
    <Badge tone="neutral" icon={<Lock className="size-3" aria-hidden />} title="Nur für die Person sichtbar, der das Projekt gehört">
      Privat{owner}
    </Badge>
  ) : (
    <Badge tone="info" icon={<UsersRound className="size-3" aria-hidden />} title="Alle angemeldeten Benutzer sehen und bearbeiten dieses Projekt">
      Geteilt{owner}
    </Badge>
  )
}
