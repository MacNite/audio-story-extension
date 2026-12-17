import { AlertCircle, Check, Loader2, RotateCcw } from 'lucide-react'
import { useSave } from '../../hooks/useSave'
import { cn } from '../../lib/cn'

/** „Gespeichert“ · „Speichert …“ · „Nicht gespeichert – erneut versuchen“ */
export function SaveStatus({ className }: { className?: string }) {
  const { state, error, retryAll } = useSave()
  return (
    <div className={cn('inline-flex items-center gap-1.5 text-xs font-medium', className)} aria-live="polite" data-testid="save-status">
      {state === 'saving' ? (
        <span className="inline-flex items-center gap-1.5 text-muted">
          <Loader2 className="size-3.5 animate-spin" aria-hidden />
          Speichert …
        </span>
      ) : state === 'error' ? (
        <button
          type="button"
          onClick={retryAll}
          title={error ? `${error.message}${error.hint ? ` – ${error.hint}` : ''}` : undefined}
          className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-0.5 text-danger hover:bg-danger-soft"
        >
          <AlertCircle className="size-3.5" aria-hidden />
          Nicht gespeichert – erneut versuchen
          <RotateCcw className="size-3" aria-hidden />
        </button>
      ) : state === 'saved' ? (
        <span className="inline-flex items-center gap-1.5 text-success">
          <Check className="size-3.5" aria-hidden />
          Gespeichert
        </span>
      ) : (
        <span className="inline-flex items-center gap-1.5 text-subtle">
          <Check className="size-3.5" aria-hidden />
          Gespeichert
        </span>
      )}
    </div>
  )
}
