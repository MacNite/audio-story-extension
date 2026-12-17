import * as RToast from '@radix-ui/react-toast'
import { CheckCircle2, AlertCircle, Info, X } from 'lucide-react'
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import { cn } from '../../lib/cn'

type ToastTone = 'success' | 'error' | 'info'
interface ToastItem {
  id: number
  tone: ToastTone
  title: string
  description?: string
}

interface ToastApi {
  show: (t: Omit<ToastItem, 'id'>) => void
  success: (title: string, description?: string) => void
  error: (title: string, description?: string | null) => void
  info: (title: string, description?: string) => void
}

const Ctx = createContext<ToastApi | null>(null)
let counter = 0

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])
  const show = useCallback((t: Omit<ToastItem, 'id'>) => {
    counter += 1
    const id = counter
    setItems((prev) => [...prev.slice(-3), { ...t, id }])
  }, [])
  const api = useMemo<ToastApi>(
    () => ({
      show,
      success: (title, description) => show({ tone: 'success', title, description }),
      error: (title, description) => show({ tone: 'error', title, description: description ?? undefined }),
      info: (title, description) => show({ tone: 'info', title, description }),
    }),
    [show],
  )
  return (
    <Ctx.Provider value={api}>
      <RToast.Provider swipeDirection="right" duration={5000} label="Benachrichtigung">
        {children}
        {items.map((t) => (
          <RToast.Root
            key={t.id}
            type={t.tone === 'error' ? 'foreground' : 'background'}
            duration={t.tone === 'error' ? 9000 : 4500}
            onOpenChange={(open) => {
              if (!open) setItems((prev) => prev.filter((x) => x.id !== t.id))
            }}
            className={cn(
              'flex items-start gap-3 rounded-xl border bg-surface-1 px-4 py-3 shadow-card animate-fade-in',
              t.tone === 'error' ? 'border-danger/50' : t.tone === 'success' ? 'border-success/40' : 'border-line',
            )}
          >
            {t.tone === 'success' ? (
              <CheckCircle2 className="mt-0.5 size-4 text-success" aria-hidden />
            ) : t.tone === 'error' ? (
              <AlertCircle className="mt-0.5 size-4 text-danger" aria-hidden />
            ) : (
              <Info className="mt-0.5 size-4 text-info" aria-hidden />
            )}
            <div className="min-w-0 flex-1">
              <RToast.Title className="text-sm font-semibold">{t.title}</RToast.Title>
              {t.description ? (
                <RToast.Description className="mt-0.5 text-sm text-muted">{t.description}</RToast.Description>
              ) : null}
            </div>
            <RToast.Close className="rounded-md p-1 text-muted hover:text-fg" aria-label="Hinweis schließen">
              <X className="size-3.5" aria-hidden />
            </RToast.Close>
          </RToast.Root>
        ))}
        <RToast.Viewport className="fixed right-3 bottom-28 z-[70] flex w-[min(92vw,380px)] flex-col gap-2 outline-none" />
      </RToast.Provider>
    </Ctx.Provider>
  )
}

export function useToast(): ToastApi {
  const v = useContext(Ctx)
  if (!v) throw new Error('ToastProvider fehlt')
  return v
}
