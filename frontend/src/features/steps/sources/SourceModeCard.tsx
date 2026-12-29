import { useQuery } from '@tanstack/react-query'
import { BookCopy, BookOpenText } from 'lucide-react'
import { useId } from 'react'
import { Link } from 'react-router'
import { scriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { SourceMode } from '../../../api/types'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { useProjectSetting } from '../../../hooks/useProjectSetting'
import { cn } from '../../../lib/cn'
import { sentences } from '../../../lib/format'
import { stepPath } from '../../project/steps'

const OPTIONS: { value: SourceMode; label: string; icon: typeof BookCopy }[] = [
  { value: 'separate_books', label: 'Mehrere Hörbücher', icon: BookCopy },
  { value: 'same_book_chapters', label: 'Kapitel desselben Hörbuchs', icon: BookOpenText },
]

const EXPLAIN: Record<SourceMode, string> = {
  separate_books: 'Jede Datei ist ein eigenes Werk. Kapitel werden je Werk gezählt; die Text-KI hält die Bücher auseinander.',
  same_book_chapters:
    'Alle Dateien zusammen sind ein Werk. Die Reihenfolge unten ist die Erzählreihenfolge – die Text-KI liest sie als fortlaufende Kapitel.',
}

/** Schritt 1: Sind die Dateien eigene Werke oder Kapitel eines Werks? Wirkt auf Serienbibel und Skript. */
export function SourceModeCard({ projectId, mode }: { projectId: string; mode: SourceMode }) {
  const uid = useId()
  const setting = useProjectSetting(projectId, 'source_mode', mode)
  const bible = useQuery({ queryKey: qk.bible(projectId), queryFn: () => scriptApi.bible(projectId) })
  const reasons = bible.data?.content && bible.data.stale ? (bible.data.stale_reasons ?? []) : []
  return (
    <fieldset className="hw-card min-w-0 space-y-3 p-4" data-testid="source-mode" data-mode={setting.value} aria-describedby={`${uid}-hilfe`}>
      <legend className="sr-only">Art der Quellen</legend>
      <p className="font-semibold" aria-hidden>
        Was sind diese Dateien?
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        {OPTIONS.map((o) => {
          const on = setting.value === o.value
          return (
            <label
              key={o.value}
              className={cn(
                'flex min-w-0 cursor-pointer items-center gap-2.5 rounded-xl border px-3 py-2.5 text-sm font-medium transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-accent',
                on ? 'border-accent bg-accent-soft/50' : 'border-line bg-surface-1 hover:border-line-strong',
                setting.saving && 'opacity-70',
              )}
            >
              <input
                type="radio"
                name={`${uid}-art`}
                value={o.value}
                checked={on}
                onChange={() => void setting.change(o.value)}
                className="size-4 shrink-0 accent-[var(--hw-accent)]"
              />
              <o.icon className="size-4 shrink-0 text-accent-text" aria-hidden />
              <span className="min-w-0">{o.label}</span>
            </label>
          )
        })}
      </div>
      <p className="text-sm text-muted" id={`${uid}-hilfe`} data-testid="source-mode-help">
        {EXPLAIN[setting.value]} Beim Umschalten bleiben Dateien, Transkripte und Sprecher unverändert.
      </p>
      {setting.error ? <ErrorBox message={setting.error.message} hint={setting.error.hint} compact /> : null}
      {reasons.length ? (
        <Notice
          tone="warning"
          title="Die Serienbibel ist veraltet"
          testId="source-mode-stale"
          action={
            <Link className="text-sm font-medium text-accent-text underline" to={`${stepPath(projectId, 5)}?tab=bibel`}>
              Zur Serienbibel
            </Link>
          }
        >
          {sentences(reasons)} Nichts wurde gelöscht – erzeuge sie in Schritt 5 neu, wenn du die Änderung übernehmen willst.
        </Notice>
      ) : null}
    </fieldset>
  )
}
