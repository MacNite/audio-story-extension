import { Music2 } from 'lucide-react'
import type { InsertEntry } from '../../../api/resources'
import { formatPrecise } from '../../../lib/format'
import { ORIGIN_LABEL, SCOPE_LABEL } from './cueLogic'

/** Markierungen im Skript: Hier läuft eine Audioressource. Deutlich vom gesprochenen Text abgesetzt. */
export function CueMarkers({ entries, as: Tag = 'div' }: { entries: InsertEntry[] | undefined; as?: 'div' | 'li' }) {
  if (!entries?.length) return null
  return (
    <Tag className="space-y-1">
      {entries.map((e) => (
        <div
          key={`${e.key}@${e.anchor}`}
          role="note"
          aria-label={`Audioressource, nicht gesprochen: ${e.title}`}
          className="flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-lg border border-dashed border-accent/50 bg-accent-soft/50 px-3 py-1.5 text-xs"
          data-testid="cue-marker"
        >
          <Music2 className="size-3.5 shrink-0 text-accent-text" aria-hidden />
          <span className="font-semibold break-words">{e.title}</span>
          <span className="text-muted">
            {SCOPE_LABEL[e.scope]} · {formatPrecise(e.duration)} · {ORIGIN_LABEL[e.origin]} · nicht gesprochen
          </span>
        </div>
      ))}
    </Tag>
  )
}
