import { createContext, useContext, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

interface Ctx {
  el: HTMLElement | null
  setEl: (el: HTMLElement | null) => void
}
const SlotCtx = createContext<Ctx | null>(null)

export function ToolSlotProvider({ children }: { children: ReactNode }) {
  const [el, setEl] = useState<HTMLElement | null>(null)
  return <SlotCtx.Provider value={{ el, setEl }}>{children}</SlotCtx.Provider>
}

/** Ziel im rechten Werkzeugbereich. */
export function ToolSlotTarget() {
  const ctx = useContext(SlotCtx)
  return <div ref={(node) => ctx?.setEl(node)} data-testid="tool-slot" />
}

/** Schrittspezifische Werkzeuge in den rechten Bereich rendern. */
export function ToolPortal({ children }: { children: ReactNode }) {
  const ctx = useContext(SlotCtx)
  if (!ctx?.el) return null
  return createPortal(children, ctx.el)
}
