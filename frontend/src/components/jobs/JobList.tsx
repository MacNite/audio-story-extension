import { ListChecks } from 'lucide-react'
import { useState } from 'react'
import type { Job } from '../../api/types'
import { isActive } from '../../hooks/useJobs'
import { JobCard } from './JobCard'

export function JobList({ jobs, loading }: { jobs: Job[] | undefined; loading?: boolean }) {
  const [showAll, setShowAll] = useState(false)
  const list = jobs ?? []
  const active = list.filter(isActive)
  const recent = list.filter((j) => !isActive(j))
  const shown = showAll ? recent : recent.slice(0, 4)
  return (
    <div className="space-y-3" data-testid="job-list">
      {loading ? <p className="text-sm text-muted">Aufträge werden geladen …</p> : null}
      {!loading && list.length === 0 ? (
        <p className="flex items-center gap-2 text-sm text-muted">
          <ListChecks className="size-4" aria-hidden /> Noch keine Aufträge.
        </p>
      ) : null}
      {active.length > 0 ? (
        <div className="space-y-2">
          <p className="hw-eyebrow">Laufend</p>
          {active.map((j) => (
            <JobCard key={j.id} job={j} />
          ))}
        </div>
      ) : null}
      {recent.length > 0 ? (
        <div className="space-y-2">
          <p className="hw-eyebrow">Zuletzt</p>
          {shown.map((j) => (
            <JobCard key={j.id} job={j} compact />
          ))}
          {recent.length > 4 ? (
            <button type="button" className="text-xs font-medium text-accent-text hover:underline" onClick={() => setShowAll((v) => !v)}>
              {showAll ? 'Weniger anzeigen' : `Alle ${recent.length} anzeigen`}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
