import * as RD from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '../../lib/cn'

export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  size = 'md',
  trigger,
  testId,
}: {
  open?: boolean
  onOpenChange?: (open: boolean) => void
  title: string
  description?: ReactNode
  children?: ReactNode
  footer?: ReactNode
  size?: 'sm' | 'md' | 'lg' | 'xl'
  trigger?: ReactNode
  testId?: string
}) {
  const width = { sm: 'max-w-md', md: 'max-w-xl', lg: 'max-w-3xl', xl: 'max-w-5xl' }[size]
  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      {trigger ? <RD.Trigger asChild>{trigger}</RD.Trigger> : null}
      <RD.Portal>
        <RD.Overlay className="fixed inset-0 z-50 bg-black/55 backdrop-blur-[2px] animate-fade-in" />
        <RD.Content
          data-testid={testId}
          className={cn(
            'fixed top-1/2 left-1/2 z-50 flex max-h-[min(90dvh,900px)] w-[calc(100vw-1.5rem)] -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border border-line bg-surface-1 shadow-card animate-fade-in',
            width,
          )}
        >
          <div className="flex items-start gap-3 border-b border-line px-5 py-4">
            <div className="min-w-0 flex-1">
              <RD.Title className="font-display text-xl font-semibold">{title}</RD.Title>
              {description ? (
                <RD.Description className="mt-1 text-sm text-muted">{description}</RD.Description>
              ) : (
                <RD.Description className="sr-only">{title}</RD.Description>
              )}
            </div>
            <RD.Close
              className="-mt-1 -mr-2 inline-flex size-9 items-center justify-center rounded-lg text-muted hover:bg-surface-3 hover:text-fg"
              aria-label="Schließen"
            >
              <X className="size-4" aria-hidden />
            </RD.Close>
          </div>
          <div className="hw-scroll min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
          {footer ? (
            <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>
          ) : null}
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  )
}

/** Seitliches Panel (Mobile: Schritte links, Werkzeuge rechts). */
export function Sheet({
  open,
  onOpenChange,
  side,
  title,
  children,
  testId,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  side: 'left' | 'right'
  title: string
  children: ReactNode
  testId?: string
}) {
  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      <RD.Portal>
        <RD.Overlay className="fixed inset-0 z-50 bg-black/55 animate-fade-in" />
        <RD.Content
          data-testid={testId}
          className={cn(
            'fixed top-0 bottom-0 z-50 flex w-[min(88vw,360px)] flex-col border-line bg-surface-1 shadow-card',
            side === 'left' ? 'left-0 border-r animate-slide-in-left' : 'right-0 border-l animate-slide-in-right',
          )}
        >
          <div className="flex items-center gap-3 border-b border-line px-4 py-3">
            <RD.Title className="flex-1 font-display text-lg font-semibold">{title}</RD.Title>
            <RD.Description className="sr-only">{title}</RD.Description>
            <RD.Close
              className="inline-flex size-9 items-center justify-center rounded-lg text-muted hover:bg-surface-3 hover:text-fg"
              aria-label={`${title} schließen`}
            >
              <X className="size-4" aria-hidden />
            </RD.Close>
          </div>
          <div className="hw-scroll min-h-0 flex-1 overflow-y-auto">{children}</div>
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  )
}
