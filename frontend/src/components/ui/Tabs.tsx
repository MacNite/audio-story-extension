import * as RTabs from '@radix-ui/react-tabs'
import type { ReactNode } from 'react'
import { cn } from '../../lib/cn'

export const Tabs = RTabs.Root
export const TabsContent = RTabs.Content

export function TabsList({ children, label, className }: { children: ReactNode; label: string; className?: string }) {
  return (
    <RTabs.List
      aria-label={label}
      className={cn('hw-scroll flex gap-1 overflow-x-auto border-b border-line', className)}
    >
      {children}
    </RTabs.List>
  )
}

export function TabsTrigger({ value, children, className, testId }: { value: string; children: ReactNode; className?: string; testId?: string }) {
  return (
    <RTabs.Trigger
      value={value}
      data-testid={testId}
      className={cn(
        '-mb-px inline-flex items-center gap-2 border-b-2 border-transparent px-3 py-2.5 text-sm font-medium whitespace-nowrap text-muted transition-colors hover:text-fg data-[state=active]:border-accent data-[state=active]:text-fg',
        className,
      )}
    >
      {children}
    </RTabs.Trigger>
  )
}
