import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react'
import { Loader2 } from 'lucide-react'
import { cn } from '../../lib/cn'

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'subtle'
export type ButtonSize = 'sm' | 'md' | 'lg'

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
  loading?: boolean
  icon?: ReactNode
  iconRight?: ReactNode
}

const variants: Record<ButtonVariant, string> = {
  primary:
    'bg-accent text-accent-fg hover:bg-accent-hover shadow-sm font-semibold disabled:bg-surface-3 disabled:text-subtle disabled:shadow-none',
  secondary:
    'bg-surface-2 text-fg border border-line-strong hover:bg-surface-3 disabled:text-subtle disabled:hover:bg-surface-2',
  ghost: 'text-fg hover:bg-surface-3 disabled:text-subtle disabled:hover:bg-transparent',
  danger:
    'bg-danger-soft text-danger border border-danger/40 hover:bg-danger hover:text-surface-1 disabled:opacity-60 disabled:hover:bg-danger-soft disabled:hover:text-danger',
  subtle: 'text-muted hover:text-fg hover:bg-surface-2 disabled:opacity-60',
}

const sizes: Record<ButtonSize, string> = {
  sm: 'h-8 px-2.5 text-[0.8rem] gap-1.5 rounded-lg',
  md: 'h-10 px-3.5 text-sm gap-2 rounded-[10px]',
  lg: 'h-12 px-5 text-[0.95rem] gap-2.5 rounded-xl',
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'secondary', size = 'md', loading, icon, iconRight, className, children, disabled, type, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type ?? 'button'}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={cn(
        'inline-flex shrink-0 items-center justify-center whitespace-nowrap font-medium transition-colors duration-150 select-none',
        variants[variant],
        sizes[size],
        className,
      )}
      {...rest}
    >
      {loading ? <Loader2 className="size-4 animate-spin" aria-hidden /> : icon}
      {children}
      {iconRight}
    </button>
  )
})

export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  label: string
  variant?: ButtonVariant
  size?: ButtonSize
  loading?: boolean
}

/** Symbolschaltfläche mit Pflicht-Beschriftung für Screenreader. */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, variant = 'ghost', size = 'md', loading, className, children, disabled, type, ...rest },
  ref,
) {
  const dim = size === 'sm' ? 'size-8' : size === 'lg' ? 'size-12' : 'size-10'
  return (
    <button
      ref={ref}
      type={type ?? 'button'}
      aria-label={label}
      title={label}
      disabled={disabled || loading}
      className={cn(
        'inline-flex shrink-0 items-center justify-center rounded-[10px] transition-colors duration-150',
        variants[variant],
        dim,
        className,
      )}
      {...rest}
    >
      {loading ? <Loader2 className="size-4 animate-spin" aria-hidden /> : children}
    </button>
  )
})
