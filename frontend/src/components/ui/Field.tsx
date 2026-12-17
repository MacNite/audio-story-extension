import * as RCheckbox from '@radix-ui/react-checkbox'
import * as RSwitch from '@radix-ui/react-switch'
import * as RSlider from '@radix-ui/react-slider'
import { Check } from 'lucide-react'
import { forwardRef, useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react'
import { cn } from '../../lib/cn'

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Input(
  { className, ...rest },
  ref,
) {
  return <input ref={ref} className={cn('hw-input', className)} {...rest} />
})

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  function Textarea({ className, ...rest }, ref) {
    // Eigene Mindesthöhe des Aufrufers hat Vorrang (kein Tailwind-Merge im Projekt)
    const ownMinHeight = /(^|\s)min-h-/.test(className ?? '')
    return <textarea ref={ref} className={cn('hw-input resize-y', !ownMinHeight && 'min-h-[5rem]', className)} {...rest} />
  },
)

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(function Select(
  { className, children, ...rest },
  ref,
) {
  return (
    <select ref={ref} className={cn('hw-input appearance-auto pr-8', className)} {...rest}>
      {children}
    </select>
  )
})

/** Beschriftetes Feld mit optionaler Hilfe und Fehlermeldung (per aria verknüpft). */
export function Field({
  label,
  help,
  error,
  children,
  className,
  htmlFor,
}: {
  label: ReactNode
  help?: ReactNode
  error?: string | null
  children: (ids: { id: string; describedBy: string | undefined }) => ReactNode
  className?: string
  htmlFor?: string
}) {
  const auto = useId()
  const id = htmlFor ?? auto
  const helpId = help ? `${id}-help` : undefined
  const errId = error ? `${id}-err` : undefined
  const describedBy = [helpId, errId].filter(Boolean).join(' ') || undefined
  return (
    <div className={className}>
      <label htmlFor={id} className="hw-label">
        {label}
      </label>
      {children({ id, describedBy })}
      {help ? (
        <p id={helpId} className="mt-1 text-xs text-subtle">
          {help}
        </p>
      ) : null}
      {error ? (
        <p id={errId} className="mt-1 text-xs font-medium text-danger">
          {error}
        </p>
      ) : null}
    </div>
  )
}

export function Checkbox({
  checked,
  onCheckedChange,
  label,
  disabled,
  id,
  className,
  testId,
}: {
  checked: boolean
  onCheckedChange: (v: boolean) => void
  label: ReactNode
  disabled?: boolean
  id?: string
  className?: string
  testId?: string
}) {
  const auto = useId()
  const cid = id ?? auto
  return (
    <div className={cn('flex items-start gap-2.5', className)}>
      <RCheckbox.Root
        id={cid}
        checked={checked}
        disabled={disabled}
        data-testid={testId}
        onCheckedChange={(v) => onCheckedChange(v === true)}
        className="mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-md border border-line-strong bg-surface-2 data-[state=checked]:border-accent data-[state=checked]:bg-accent disabled:opacity-50"
      >
        <RCheckbox.Indicator>
          <Check className="size-3.5 text-accent-fg" strokeWidth={3} aria-hidden />
        </RCheckbox.Indicator>
      </RCheckbox.Root>
      <label htmlFor={cid} className="cursor-pointer text-sm leading-snug text-fg select-none">
        {label}
      </label>
    </div>
  )
}

export function Switch({
  checked,
  onCheckedChange,
  label,
  disabled,
}: {
  checked: boolean
  onCheckedChange: (v: boolean) => void
  label: string
  disabled?: boolean
}) {
  const id = useId()
  return (
    <div className="flex items-center gap-2.5">
      <RSwitch.Root
        id={id}
        checked={checked}
        disabled={disabled}
        onCheckedChange={onCheckedChange}
        className="relative inline-flex h-6 w-10 shrink-0 items-center rounded-full border border-line-strong bg-surface-3 transition-colors data-[state=checked]:border-accent data-[state=checked]:bg-accent disabled:opacity-50"
      >
        <RSwitch.Thumb className="block size-4.5 translate-x-0.5 rounded-full bg-fg shadow transition-transform data-[state=checked]:translate-x-[1.1rem] data-[state=checked]:bg-accent-fg" />
      </RSwitch.Root>
      <label htmlFor={id} className="cursor-pointer text-sm select-none">
        {label}
      </label>
    </div>
  )
}

export function Slider({
  value,
  min,
  max,
  step,
  onValueChange,
  onValueCommit,
  label,
  disabled,
  format,
}: {
  value: number
  min: number
  max: number
  step: number
  onValueChange: (v: number) => void
  onValueCommit?: (v: number) => void
  label: string
  disabled?: boolean
  format?: (v: number) => string
}) {
  return (
    <div className="flex items-center gap-3">
      <RSlider.Root
        className="relative flex h-5 flex-1 touch-none items-center select-none"
        value={[value]}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        onValueChange={(v) => onValueChange(v[0] ?? value)}
        onValueCommit={(v) => onValueCommit?.(v[0] ?? value)}
      >
        <RSlider.Track className="relative h-1.5 flex-1 rounded-full bg-surface-3">
          <RSlider.Range className="absolute h-full rounded-full bg-accent" />
        </RSlider.Track>
        <RSlider.Thumb
          aria-label={label}
          className="block size-4 rounded-full border-2 border-accent bg-surface-1 shadow focus-visible:outline-2 focus-visible:outline-focus"
        />
      </RSlider.Root>
      <span className="w-16 text-right text-xs text-muted tabular-nums">{format ? format(value) : value}</span>
    </div>
  )
}

/** Segmentierte Auswahl als Radiogruppe (tastaturbedienbar). */
export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
  disabled,
  size = 'md',
}: {
  value: T
  options: { value: T; label: string }[]
  onChange: (v: T) => void
  label: string
  disabled?: boolean
  size?: 'sm' | 'md'
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-xl border border-line-strong bg-surface-2 p-0.5">
      {options.map((o) => {
        const active = o.value === value
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={active}
            disabled={disabled}
            onClick={() => onChange(o.value)}
            onKeyDown={(e) => {
              const idx = options.findIndex((x) => x.value === value)
              if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
                e.preventDefault()
                onChange(options[(idx + 1) % options.length].value)
              } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
                e.preventDefault()
                onChange(options[(idx - 1 + options.length) % options.length].value)
              }
            }}
            tabIndex={active ? 0 : -1}
            className={cn(
              'rounded-[9px] font-medium transition-colors disabled:opacity-50',
              size === 'sm' ? 'px-2.5 py-1 text-xs' : 'px-3 py-1.5 text-sm',
              active ? 'bg-accent-soft text-accent-text shadow-sm' : 'text-muted hover:text-fg',
            )}
          >
            {o.label}
          </button>
        )
      })}
    </div>
  )
}
