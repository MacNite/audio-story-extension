export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" className={className} aria-hidden>
      <rect width="64" height="64" rx="14" className="fill-surface-3" />
      <g className="fill-accent">
        <rect x="12" y="26" width="5" height="12" rx="2.5" />
        <rect x="21" y="18" width="5" height="28" rx="2.5" />
        <rect x="30" y="12" width="5" height="40" rx="2.5" />
        <rect x="39" y="20" width="5" height="24" rx="2.5" />
        <rect x="48" y="27" width="5" height="10" rx="2.5" />
      </g>
    </svg>
  )
}
