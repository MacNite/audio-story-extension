import { ChevronDown, Search } from 'lucide-react'
import { useId, useState } from 'react'
import type { Speaker } from '../../../api/types'
import { Checkbox, Input } from '../../../components/ui/Field'
import { cn } from '../../../lib/cn'
import { filterSpeakers, speakerSummary } from './speakerLogic'

type Entry = Pick<Speaker, 'id' | 'name' | 'color' | 'source_name'>

/** Ab so vielen Einträgen lohnt sich ein Suchfeld. */
const SEARCH_FROM = 8

/**
 * Eingeklappte Mehrfachauswahl der Sprecher einer Rolle. Klappt nur über den Auslöser auf und zu – nie durch
 * Speichern, neu geladene Daten oder eine einzelne Auswahl. Der Bereich liegt im Seitenfluss (keine Ebene über
 * dem Player) und scrollt für sich.
 */
export function SpeakerPicker({
  speakers,
  value,
  onToggle,
  label = 'Gesprochen von (Sprecher)',
}: {
  speakers: Entry[]
  value: string[]
  onToggle: (speakerId: string, selected: boolean) => void
  label?: string
}) {
  const uid = useId()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const chosen = speakers.filter((s) => value.includes(s.id))
  const hits = filterSpeakers(speakers, query)
  return (
    <div className="min-w-0" data-testid="speaker-picker">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={`${uid}-liste`}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full min-w-0 items-center gap-2 rounded-lg border border-line bg-surface-2 px-3 py-2 text-left text-sm hover:border-line-strong"
        data-testid="speaker-picker-toggle"
      >
        <span className="min-w-0 flex-1">
          <span className="block text-xs font-semibold text-muted">{label}</span>
          <span className="flex min-w-0 items-center gap-1.5">
            {chosen[0] ? <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: chosen[0].color }} aria-hidden /> : null}
            <span className={cn('min-w-0 truncate', !chosen.length && 'text-muted')} data-testid="speaker-picker-summary">
              {speakerSummary(chosen.map((s) => s.name))}
            </span>
          </span>
        </span>
        <ChevronDown className={cn('size-4 shrink-0 text-muted transition-transform', open && 'rotate-180')} aria-hidden />
      </button>
      <div id={`${uid}-liste`} hidden={!open} role="group" aria-label={label}>
        {open ? (
          <div className="mt-2 space-y-2 rounded-lg border border-line bg-surface-1 p-2">
            {speakers.length >= SEARCH_FROM ? (
              <div className="relative">
                <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-subtle" aria-hidden />
                <Input
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  // Im Dialog „Neue Rolle“ soll Enter nicht das Formular absenden
                  onKeyDown={(e) => e.key === 'Enter' && e.preventDefault()}
                  placeholder="Name oder Quelle suchen"
                  aria-label="Sprecher suchen"
                  className="h-9 py-1 pl-8 text-sm"
                />
              </div>
            ) : null}
            {speakers.length ? (
              <ul className="hw-scroll max-h-60 space-y-0.5 overflow-x-hidden overflow-y-auto overscroll-contain" data-testid="speaker-picker-list">
                {hits.map((s) => (
                  <li key={s.id} className="rounded-md px-1.5 py-1.5 hover:bg-surface-2">
                    <Checkbox
                      checked={value.includes(s.id)}
                      onCheckedChange={(v) => onToggle(s.id, v)}
                      label={
                        <span className="block min-w-0 [overflow-wrap:anywhere]">
                          <span className="mr-1.5 inline-block size-2.5 rounded-full align-middle" style={{ backgroundColor: s.color }} aria-hidden />
                          {s.name} <span className="text-xs text-subtle">({s.source_name})</span>
                        </span>
                      }
                    />
                  </li>
                ))}
              </ul>
            ) : (
              <p className="px-1 text-sm text-muted">Noch keine Sprecher erkannt.</p>
            )}
            {speakers.length && !hits.length ? <p className="px-1 text-sm text-muted">Kein Sprecher passt zur Suche.</p> : null}
          </div>
        ) : null}
      </div>
    </div>
  )
}
