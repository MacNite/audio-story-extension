import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Ban,
  BellOff,
  Check,
  ChevronDown,
  Clock3,
  ListPlus,
  MoreHorizontal,
  Pencil,
  RotateCcw,
  SkipForward,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  UserCheck,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { soundApi, type BulkAction, type PlanDetail, type SoundEvent, type SoundOverview } from '../../../api/sound'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Select } from '../../../components/ui/Field'
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from '../../../components/ui/Menu'
import { useToast } from '../../../components/ui/Toast'
import { upsertJob } from '../../../hooks/useJobs'
import { cn } from '../../../lib/cn'
import { plural } from '../../../lib/format'
import { EventEditor } from './EventEditor'
import {
  ANCHOR_LABEL,
  EVENT_TYPE_LABEL,
  OCCURRENCE_LABEL,
  STATE_LABEL,
  STATE_TONE,
  blockNumber,
  confidenceLabel,
  eventTitle,
  fallbackSummary,
  formatMs,
  groupByScene,
  licenseTone,
  type SceneGroup,
} from './soundLogic'

type Filter = 'all' | 'open' | 'assigned' | 'stale' | 'manual'

const FILTERS: { value: Filter; label: string }[] = [
  { value: 'all', label: 'Alle Ereignisse' },
  { value: 'open', label: 'Ohne Geräusch' },
  { value: 'assigned', label: 'Zugewiesen' },
  { value: 'stale', label: 'Veraltet' },
  { value: 'manual', label: 'Von Hand geändert' },
]

function matches(e: SoundEvent, f: Filter): boolean {
  switch (f) {
    case 'open':
      return !e.library_asset_id && e.state !== 'skipped' && e.event_type !== 'silence'
    case 'assigned':
      return !!e.library_asset_id
    case 'stale':
      return e.stale
    case 'manual':
      return e.manual || e.origin === 'manual'
    default:
      return true
  }
}

const BULK: { action: BulkAction; label: string }[] = [
  { action: 'accept_best', label: 'Besten zulässigen Treffer übernehmen' },
  { action: 'confirm', label: 'Bestätigen (vor Neuanalyse schützen)' },
  { action: 'unconfirm', label: 'Bestätigung aufheben' },
  { action: 'skip', label: 'Überspringen' },
  { action: 'mute', label: 'Stummschalten' },
  { action: 'unmute', label: 'Stummschaltung aufheben' },
  { action: 'discard', label: 'Verwerfen' },
  { action: 'restore', label: 'Wiederherstellen' },
]

/** Geräuschregie: Ereignisse je Szene mit Anker, Zustand, Lizenz, Begründung und schnellen Aktionen. */
export function DirectionList({
  projectId,
  plan,
  overview,
  onOpenTimeline,
}: {
  projectId: string
  plan: PlanDetail
  overview: SoundOverview
  onOpenTimeline: (sceneKey: string) => void
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const [filter, setFilter] = useState<Filter>('all')
  const [showDiscarded, setShowDiscarded] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [editing, setEditing] = useState<SoundEvent | null>(null)
  const [creating, setCreating] = useState<SceneGroup | null>(null)
  const [error, setError] = useState<unknown>(null)
  const { groups, orphans } = useMemo(
    () => groupByScene(plan.scenes, plan.events, { showDiscarded }),
    [plan.scenes, plan.events, showDiscarded],
  )
  const refresh = () => void qc.invalidateQueries({ queryKey: ['p', projectId] })

  const bulk = useMutation({
    mutationFn: ({ ids, action }: { ids: string[]; action: BulkAction }) => soundApi.bulk(plan.id, ids, action),
    onSuccess: (r) => {
      if (r.job) upsertJob(qc, r.job)
      refresh()
      setSelected(new Set())
      if (r.errors.length) toast.error(r.errors[0], r.errors.length > 1 ? `${r.errors.length - 1} weitere Hinweise` : null)
      else toast.success(r.job ? 'Übernahme gestartet' : `${plural(r.changed, 'Ereignis', 'Ereignisse')} geändert`)
    },
    onError: setError,
  })
  const patch = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Parameters<typeof soundApi.patchEvent>[1] }) => soundApi.patchEvent(id, body),
    onSuccess: refresh,
    onError: setError,
  })
  const remove = useMutation({
    mutationFn: (id: string) => soundApi.deleteEvent(id),
    onSuccess: (r) => {
      refresh()
      toast.success(r.deleted ? 'Ereignis gelöscht' : 'Vorschlag verworfen – er kommt bei einer Neuanalyse nicht wieder')
    },
    onError: setError,
  })

  const toggle = (id: string) =>
    setSelected((prev) => {
      const n = new Set(prev)
      if (n.has(id)) n.delete(id)
      else n.add(id)
      return n
    })
  const visibleIds = groups.flatMap((g) => g.events.filter((e) => matches(e, filter)).map((e) => e.id))
  const allSelected = visibleIds.length > 0 && visibleIds.every((id) => selected.has(id))

  return (
    <section aria-labelledby="sound-direction" className="space-y-4" data-testid="sound-direction">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="sound-direction" className="mr-auto font-display text-lg font-semibold">
          Geräuschregie
        </h2>
        <Select aria-label="Ereignisse filtern" value={filter} onChange={(e) => setFilter(e.target.value as Filter)} className="w-auto">
          {FILTERS.map((f) => (
            <option key={f.value} value={f.value}>
              {f.label}
            </option>
          ))}
        </Select>
        <Checkbox checked={showDiscarded} onCheckedChange={setShowDiscarded} label="Verworfene anzeigen" />
      </div>
      {plan.status === 'approved' ? (
        <Notice tone="success" title="Plan freigegeben">
          Die Produktion verwendet den eingefrorenen Stand. Jede Änderung hebt die Freigabe auf und muss erneut geprüft
          werden.
        </Notice>
      ) : null}

      <div className="sticky top-12 z-10 flex flex-wrap items-center gap-2 rounded-xl border border-line bg-surface-1/95 px-3 py-2 backdrop-blur xl:top-0">
        <Checkbox
          checked={allSelected}
          onCheckedChange={(v) => setSelected(v ? new Set(visibleIds) : new Set())}
          label={selected.size ? `${selected.size} ausgewählt` : 'Alle auswählen'}
          testId="select-all-events"
        />
        <Menu>
          <MenuTrigger asChild>
            <Button size="sm" disabled={!selected.size} iconRight={<ChevronDown className="size-3.5" aria-hidden />} data-testid="bulk-menu">
              Auswahl bearbeiten
            </Button>
          </MenuTrigger>
          <MenuContent align="start">
            {BULK.map((b) => (
              <MenuItem key={b.action} onSelect={() => bulk.mutate({ ids: [...selected], action: b.action })}>
                {b.label}
              </MenuItem>
            ))}
          </MenuContent>
        </Menu>
        <span className="ml-auto text-xs text-muted">
          Erwähnte und erinnerte Geräusche werden bewusst nicht vertont – siehe „nicht übernommen“ je Szene.
        </span>
      </div>

      {groups.map((g) => {
        const evs = g.events.filter((e) => matches(e, filter))
        const dropped = plan.analysis.dropped[g.key] ?? []
        return (
          <article key={g.key} className="hw-card overflow-hidden" aria-label={g.label} data-testid="sound-scene" data-scene-key={g.key}>
            <header className="flex flex-wrap items-center gap-2 border-b border-line bg-surface-2/60 px-4 py-2.5">
              <h3 className="mr-auto min-w-0 truncate text-sm font-semibold">{g.label}</h3>
              <Badge tone={g.scene.analyzed ? 'success' : 'neutral'}>{g.scene.analyzed ? 'analysiert' : 'nicht analysiert'}</Badge>
              <Badge>{plural(g.scene.blocks.length, 'Block', 'Blöcke')}</Badge>
              <Button size="sm" variant="ghost" icon={<SlidersHorizontal className="size-3.5" aria-hidden />} onClick={() => onOpenTimeline(g.key)}>
                Zeitleiste
              </Button>
              <Button size="sm" variant="ghost" icon={<ListPlus className="size-3.5" aria-hidden />} onClick={() => setCreating(g)} data-testid="add-event">
                Ereignis
              </Button>
            </header>
            {evs.length ? (
              <ul className="divide-y divide-line">
                {evs.map((e) => (
                  <EventRow
                    key={e.id}
                    ev={e}
                    group={g}
                    selected={selected.has(e.id)}
                    onToggle={() => toggle(e.id)}
                    onEdit={() => setEditing(e)}
                    onPatch={(body) => patch.mutate({ id: e.id, body })}
                    onDelete={() => remove.mutate(e.id)}
                  />
                ))}
              </ul>
            ) : (
              <p className="px-4 py-3 text-sm text-muted">
                {g.scene.analyzed ? 'Keine Geräusche geplant – die Szene bleibt bewusst nur gesprochen.' : 'Noch nicht analysiert.'}
              </p>
            )}
            {dropped.length ? (
              <details className="border-t border-line px-4 py-2 text-sm" data-testid="dropped">
                <summary className="cursor-pointer text-muted">{plural(dropped.length, 'Vorschlag', 'Vorschläge')} nicht übernommen</summary>
                <ul className="mt-2 space-y-1 text-xs text-muted">
                  {dropped.map((d, i) => (
                    <li key={i}>
                      <span className="font-medium text-fg">{d.description || d.query_en}</span>
                      {d.reason ? ` – ${d.reason}` : null}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </article>
        )
      })}
      {orphans.length ? (
        <Notice tone="warning" title={`${plural(orphans.length, 'Ereignis', 'Ereignisse')} ohne gültigen Block`}>
          <ul className="mt-1 space-y-1">
            {orphans.map((e) => (
              <li key={e.id} className="flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate">{eventTitle(e)}</span>
                <Button size="sm" onClick={() => setEditing(e)}>
                  Neu verankern
                </Button>
              </li>
            ))}
          </ul>
        </Notice>
      ) : null}
      {error ? <ErrorBox error={error} compact /> : null}
      {editing ? (
        <EventEditor
          key={editing.id}
          projectId={projectId}
          plan={plan}
          overview={overview}
          event={plan.events.find((x) => x.id === editing.id) ?? editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
      {creating ? (
        <EventEditor projectId={projectId} plan={plan} overview={overview} createIn={creating} onClose={() => setCreating(null)} />
      ) : null}
    </section>
  )
}

function EventRow({
  ev,
  group,
  selected,
  onToggle,
  onEdit,
  onPatch,
  onDelete,
}: {
  ev: SoundEvent
  group: SceneGroup
  selected: boolean
  onToggle: () => void
  onEdit: () => void
  onPatch: (body: Parameters<typeof soundApi.patchEvent>[1]) => void
  onDelete: () => void
}) {
  const fb = fallbackSummary(ev)
  const passive = ev.state === 'discarded' || ev.state === 'skipped' || ev.muted
  return (
    <li
      className={cn('flex flex-wrap items-start gap-3 px-4 py-3', passive && 'opacity-60', ev.stale && 'bg-warning-soft/40')}
      data-testid="sound-event"
      data-event-id={ev.id}
      data-state={ev.state}
    >
      <Checkbox checked={selected} onCheckedChange={onToggle} label={<span className="sr-only">{eventTitle(ev)} auswählen</span>} />
      <div className="min-w-[min(100%,14rem)] flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone="accent">{EVENT_TYPE_LABEL[ev.event_type]}</Badge>
          <button type="button" onClick={onEdit} className="text-left text-sm font-semibold hover:underline" data-testid="event-title">
            {eventTitle(ev)}
          </button>
          <Badge tone={STATE_TONE[ev.state]}>{STATE_LABEL[ev.state]}</Badge>
          {ev.stale ? (
            <Badge tone="warning" icon={<AlertTriangle className="size-3" aria-hidden />}>
              veraltet
            </Badge>
          ) : null}
          {ev.confirmed ? (
            <Badge tone="success" icon={<UserCheck className="size-3" aria-hidden />}>
              bestätigt
            </Badge>
          ) : null}
          {ev.manual ? <Badge icon={<Pencil className="size-3" aria-hidden />}>manuell</Badge> : null}
          {ev.muted ? <Badge icon={<BellOff className="size-3" aria-hidden />}>stumm</Badge> : null}
          {ev.priority === 'required' ? <Badge tone="warning">erforderlich</Badge> : null}
        </div>
        <p className="mt-1 text-xs text-muted">
          {blockNumber(group.scene, ev.block_sid)} · {ANCHOR_LABEL[ev.anchor]}
          {ev.offset_ms ? ` ${ev.offset_ms > 0 ? '+' : ''}${formatMs(ev.offset_ms)}` : ''} · {OCCURRENCE_LABEL[ev.occurrence]}
          {ev.query_en ? (
            <>
              {' · '}
              <span lang="en" className="font-mono">
                {ev.query_en}
              </span>
            </>
          ) : null}
          {ev.origin === 'ai' ? ` · Konfidenz ${confidenceLabel(ev.confidence)}` : ''}
        </p>
        {ev.rationale ? <p className="mt-0.5 text-xs text-subtle">Begründung: {ev.rationale}</p> : null}
        {ev.asset ? (
          <p className="mt-1 flex flex-wrap items-center gap-1.5 text-xs">
            <span className="font-medium">{ev.asset.title}</span>
            <Badge tone={licenseTone(ev.asset.license_code)}>{ev.asset.license_label}</Badge>
            {ev.asset.author ? <span className="text-muted">von {ev.asset.author}</span> : null}
            {ev.asset.status !== 'ok' || ev.asset.replaced ? <Badge tone="danger">Datei prüfen</Badge> : null}
          </p>
        ) : ev.candidates.length ? (
          <p className="mt-1 text-xs text-info">{plural(ev.candidates.length, 'Vorschlag', 'Vorschläge')} – zum Auswählen öffnen</p>
        ) : null}
        {fb ? <p className="mt-0.5 text-xs text-subtle" data-testid="fallback">{fb}</p> : null}
      </div>
      <div className="flex items-center gap-1">
        <IconButton
          label={ev.confirmed ? 'Bestätigung aufheben' : 'Bestätigen'}
          size="sm"
          onClick={() => onPatch({ confirmed: !ev.confirmed })}
          className={ev.confirmed ? 'text-success' : undefined}
        >
          <Check className="size-4" aria-hidden />
        </IconButton>
        <IconButton label="Bearbeiten" size="sm" onClick={onEdit}>
          <Pencil className="size-4" aria-hidden />
        </IconButton>
        <Menu>
          <MenuTrigger asChild>
            <IconButton label={`Weitere Aktionen für ${eventTitle(ev)}`} size="sm">
              <MoreHorizontal className="size-4" aria-hidden />
            </IconButton>
          </MenuTrigger>
          <MenuContent>
            {ev.state === 'skipped' || ev.state === 'discarded' ? (
              <MenuItem icon={<RotateCcw className="size-4" aria-hidden />} onSelect={() => onPatch({ state: 'open' })}>
                Wiederherstellen
              </MenuItem>
            ) : (
              <MenuItem icon={<SkipForward className="size-4" aria-hidden />} onSelect={() => onPatch({ state: 'skipped' })}>
                Überspringen
              </MenuItem>
            )}
            <MenuItem icon={<BellOff className="size-4" aria-hidden />} onSelect={() => onPatch({ muted: !ev.muted })}>
              {ev.muted ? 'Stummschaltung aufheben' : 'Stummschalten'}
            </MenuItem>
            {ev.origin === 'ai' ? (
              <MenuItem icon={<Sparkles className="size-4" aria-hidden />} onSelect={onEdit}>
                Vorschläge und Suche
              </MenuItem>
            ) : null}
            <MenuSeparator />
            <MenuItem icon={ev.origin === 'manual' ? <Trash2 className="size-4" aria-hidden /> : <Ban className="size-4" aria-hidden />} onSelect={onDelete} danger>
              {ev.origin === 'manual' ? 'Löschen' : 'Verwerfen'}
            </MenuItem>
          </MenuContent>
        </Menu>
        {ev.duration_ms ? (
          <span className="ml-1 hidden items-center gap-1 text-xs text-subtle sm:inline-flex" title="Gewünschte Dauer">
            <Clock3 className="size-3" aria-hidden />
            {formatMs(ev.duration_ms)}
          </span>
        ) : null}
      </div>
    </li>
  )
}
