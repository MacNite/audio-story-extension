import * as AD from '@radix-ui/react-alert-dialog'
import { useState, type ReactNode } from 'react'
import { cn } from '../../lib/cn'
import { Button } from './Button'
import { ErrorBox } from './ErrorBox'

/**
 * Bestätigungsdialog. `onConfirm` darf asynchron sein; Fehler werden im Dialog angezeigt,
 * damit nichts stillschweigend scheitert.
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  children,
  confirmLabel,
  cancelLabel = 'Abbrechen',
  onConfirm,
  danger,
  confirmDisabled,
  testId,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  children: ReactNode
  confirmLabel: string
  cancelLabel?: string
  onConfirm: () => unknown | Promise<unknown>
  danger?: boolean
  confirmDisabled?: boolean
  testId?: string
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const run = async () => {
    setBusy(true)
    setError(null)
    try {
      await onConfirm()
      onOpenChange(false)
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }
  return (
    <AD.Root
      open={open}
      onOpenChange={(o) => {
        if (!o) setError(null)
        onOpenChange(o)
      }}
    >
      <AD.Portal>
        <AD.Overlay className="fixed inset-0 z-50 bg-black/55 backdrop-blur-[2px] animate-fade-in" />
        <AD.Content
          data-testid={testId}
          className="fixed top-1/2 left-1/2 z-50 flex max-h-[90dvh] w-[calc(100vw-1.5rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 flex-col gap-4 overflow-y-auto rounded-2xl border border-line bg-surface-1 p-5 shadow-card animate-fade-in"
        >
          <AD.Title className="font-display text-xl font-semibold">{title}</AD.Title>
          <AD.Description asChild>
            <div className="space-y-2 text-sm text-muted">{children}</div>
          </AD.Description>
          {error ? <ErrorBox error={error} compact /> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <AD.Cancel asChild>
              <Button variant="ghost">{cancelLabel}</Button>
            </AD.Cancel>
            <Button
              variant={danger ? 'danger' : 'primary'}
              className={cn(danger && 'bg-danger text-surface-1 hover:bg-danger/90')}
              loading={busy}
              disabled={confirmDisabled}
              onClick={(e) => {
                e.preventDefault()
                void run()
              }}
            >
              {confirmLabel}
            </Button>
          </div>
        </AD.Content>
      </AD.Portal>
    </AD.Root>
  )
}
