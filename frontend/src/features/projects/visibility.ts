import type { ProjectVisibility } from '../../api/types'

export const VISIBILITY_OPTIONS: { value: ProjectVisibility; label: string }[] = [
  { value: 'private', label: 'Nur für mich' },
  { value: 'shared', label: 'Für alle Benutzer' },
]
