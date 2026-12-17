import { Loader2 } from 'lucide-react'
import { cn } from '../../lib/cn'

export function Spinner({ label = 'Lädt …', className }: { label?: string; className?: string }) {
  return (
    <span role="status" className={cn('inline-flex items-center gap-2 text-sm text-muted', className)}>
      <Loader2 className="size-4 animate-spin" aria-hidden />
      <span>{label}</span>
    </span>
  )
}

export function PageSpinner({ label = 'Lädt …' }: { label?: string }) {
  return (
    <div className="flex min-h-[40vh] items-center justify-center">
      <Spinner label={label} />
    </div>
  )
}
