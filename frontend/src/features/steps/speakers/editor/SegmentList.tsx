import { useEffect, useRef, useState } from 'react'
import type { TimelineSegment } from '../../../../api/types'
import { cn } from '../../../../lib/cn'
import { formatClock } from '../../../../lib/format'
import { matches, statusText, type Cast, type EditorFilter } from './editorLogic'
import type { PickKind } from './Tracks'

const ROW = 60
const HEIGHT = 360

/** Gleiche Auswahl als Liste – für schmale Bildschirme und alle, die lieber Text als Blöcke lesen. */
export function SegmentList({
  segments,
  cast,
  filter,
  selected,
  active,
  onPick,
}: {
  segments: TimelineSegment[]
  cast: Cast
  filter: EditorFilter
  selected: Set<string>
  active: string | null
  onPick: (id: string, kind: PickKind) => void
}) {
  const box = useRef<HTMLUListElement>(null)
  const [top, setTop] = useState(0)
  const rows = segments.filter((s) => matches(s, filter, cast))
  const at = rows.findIndex((s) => (active ? s.id === active : selected.has(s.id)))
  useEffect(() => {
    const el = box.current
    if (!el || at < 0) return
    if (at * ROW < el.scrollTop || (at + 1) * ROW > el.scrollTop + el.clientHeight) el.scrollTop = Math.max(0, at * ROW - ROW)
  }, [at])
  if (!rows.length) return <p className="p-3 text-sm text-muted">Kein Abschnitt passt zum Filter.</p>
  const i = Math.max(0, Math.floor(top / ROW) - 4)
  const j = Math.min(rows.length, i + Math.ceil(HEIGHT / ROW) + 8)
  return (
    <ul
      ref={box}
      onScroll={(e) => setTop(e.currentTarget.scrollTop)}
      className="hw-scroll relative overflow-y-auto"
      style={{ maxHeight: HEIGHT }}
      aria-label="Abschnittsliste"
      data-testid="segment-list"
    >
      <li aria-hidden style={{ height: i * ROW }} />
      {rows.slice(i, j).map((s) => {
        const on = selected.has(s.id)
        return (
          <li key={s.id} style={{ height: ROW }} className={cn('flex items-center gap-2 border-b border-line', on && 'bg-accent-soft')}>
            <label className="flex size-10 shrink-0 items-center justify-center">
              <input type="checkbox" className="size-4" checked={on} onChange={() => onPick(s.id, 'toggle')} aria-label={`Abschnitt ${formatClock(s.start)} markieren`} />
            </label>
            <button type="button" aria-current={active === s.id || undefined} onClick={() => onPick(s.id, 'single')} className="min-w-0 flex-1 py-1 pr-2 text-left">
              <span className="block truncate text-sm">{s.text}</span>
              <span className="block truncate text-xs text-muted">
                <span className="tabular-nums">{formatClock(s.start)}</span> · {statusText(s, cast)}
              </span>
            </button>
          </li>
        )
      })}
      <li aria-hidden style={{ height: (rows.length - j) * ROW }} />
    </ul>
  )
}
