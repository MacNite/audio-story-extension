import { cn } from '../../lib/cn'

export function ProgressBar({
  value,
  label,
  indeterminate,
  tone = 'accent',
  className,
}: {
  value: number
  label: string
  indeterminate?: boolean
  tone?: 'accent' | 'warning' | 'danger' | 'success'
  className?: string
}) {
  const color =
    tone === 'warning' ? 'bg-warning' : tone === 'danger' ? 'bg-danger' : tone === 'success' ? 'bg-success' : 'bg-accent'
  const v = Math.max(0, Math.min(100, value))
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={indeterminate ? undefined : Math.round(v)}
      className={cn('h-1.5 w-full overflow-hidden rounded-full bg-surface-3', className)}
    >
      <div
        className={cn('h-full rounded-full transition-[width] duration-300 ease-out', color, indeterminate && 'animate-pulse-soft')}
        style={{ width: indeterminate ? '35%' : `${v}%` }}
      />
    </div>
  )
}
