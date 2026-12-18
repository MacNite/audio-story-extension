import { AlertTriangle } from 'lucide-react'
import { NavLink } from 'react-router'
import type { StepInfo } from '../../api/types'
import { StepStatusBadge } from '../../components/ui/Badge'
import { cn } from '../../lib/cn'
import { STEP_DEFS, stepPath } from './steps'

export function StepRail({
  projectId,
  steps,
  current,
  onNavigate,
}: {
  projectId: string
  steps: StepInfo[] | undefined
  current: number
  onNavigate?: () => void
}) {
  return (
    <nav aria-label="Arbeitsschritte" className="p-3" data-testid="step-rail">
      <ol className="space-y-1">
        {STEP_DEFS.map((def) => {
          const info = steps?.find((s) => s.n === def.n)
          const active = def.n === current
          const locked = info?.status === 'gesperrt'
          const optionalOff = info?.status === 'optional'
          const Icon = def.icon
          return (
            <li key={def.n}>
              <NavLink
                to={stepPath(projectId, def.n)}
                onClick={onNavigate}
                aria-current={active ? 'step' : undefined}
                data-testid={`step-link-${def.n}`}
                className={cn(
                  'group flex gap-3 rounded-xl border px-3 py-2.5 transition-colors',
                  active
                    ? 'border-accent/50 bg-accent-soft/60'
                    : 'border-transparent hover:border-line hover:bg-surface-2',
                  (locked || optionalOff) && !active && 'opacity-70',
                )}
              >
                <span
                  className={cn(
                    'mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg text-xs font-bold tabular-nums',
                    active ? 'bg-accent text-accent-fg' : 'bg-surface-3 text-muted',
                  )}
                  aria-hidden
                >
                  {String(def.n).padStart(2, '0')}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <Icon className={cn('size-3.5 shrink-0', active ? 'text-accent-text' : 'text-subtle')} aria-hidden />
                    <span className={cn('truncate text-sm font-semibold', active ? 'text-fg' : 'text-fg/90')}>{def.title}</span>
                  </span>
                  <span className="mt-1 flex flex-wrap items-center gap-1.5">
                    {info ? <StepStatusBadge status={info.status} /> : <span className="h-5" />}
                    {info?.stale?.length ? (
                      <span className="inline-flex items-center gap-1 text-[0.7rem] font-medium text-warning" title={info.stale.join(' · ')}>
                        <AlertTriangle className="size-3" aria-hidden />
                        <span className="sr-only">Veraltet: </span>
                        {info.stale.length}
                      </span>
                    ) : null}
                  </span>
                  {info?.detail ? <span className="mt-1 block text-xs leading-snug text-muted">{info.detail}</span> : null}
                </span>
              </NavLink>
            </li>
          )
        })}
      </ol>
    </nav>
  )
}
