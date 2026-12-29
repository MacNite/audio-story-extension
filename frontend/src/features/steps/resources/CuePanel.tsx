import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowDown, ArrowUp, ListOrdered, Music2, Pencil, Play, Plus, RotateCcw, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import {
  resourceApi,
  resourceKeys,
  type AudioResource,
  type CueLayer,
  type CueOrigin,
  type CueOverview,
  type CueProblem,
  type InsertEntry,
  type LayerState,
  type Placement,
  type SequenceChapter,
} from '../../../api/resources'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Select, Switch } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { cn } from '../../../lib/cn'
import { formatBytes, formatClock, formatDuration, formatPrecise, plural } from '../../../lib/format'
import { stepPath } from '../../project/steps'
import { BoundaryPreview } from './BoundaryPreview'
import { PlacementDialog, type PlacementDraft } from './PlacementDialog'
import {
  ORIGIN_LABEL,
  PLACEMENT_LABEL,
  SCOPE_LABEL,
  addCues,
  anchorKeys,
  effectiveCues,
  effectiveRule,
  hasOverrides,
  moveAtAnchor,
  patchCue,
  removeCue,
  resourceTrack,
  withRule,
  type EffectiveCue,
} from './cueLogic'
import { useCueLayer, useCueOverview } from './useCues'

type Change = (fn: (current: LayerState, data: CueOverview) => LayerState) => Promise<unknown>
type DialogState = { initial: Partial<PlacementDraft>; editing: EffectiveCue | null }

const PLACEMENTS = Object.keys(PLACEMENT_LABEL) as Placement[]

function OriginBadge({ origin }: { origin: CueOrigin }) {
  return <Badge tone={origin === 'production' ? 'accent' : origin === 'script' ? 'info' : 'neutral'}>{ORIGIN_LABEL[origin]}</Badge>
}

function CueRow({
  item,
  data,
  layer,
  editable,
  title,
  change,
  onEdit,
}: {
  item: EffectiveCue
  data: CueOverview
  layer: CueLayer
  editable: boolean
  title: string
  change: Change
  onEdit: () => void
}) {
  const use = data[layer].uses.find((u) => u.key === item.key)
  const { cue } = item
  const own = item.origin === layer
  const where = cue.target_label ? `${SCOPE_LABEL[cue.scope]} · ${cue.target_label}` : SCOPE_LABEL[cue.scope]
  return (
    <li className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface-2 px-3 py-2" data-testid="cue-row">
      <span className="min-w-0 flex-1 basis-48 text-sm break-words">
        {where}
        {use?.stale ? (
          <span className="mt-0.5 flex items-center gap-1 text-xs font-medium text-danger">
            <AlertTriangle className="size-3.5" aria-hidden /> Ziel nicht vorhanden
          </span>
        ) : null}
      </span>
      <OriginBadge origin={item.origin} />
      {editable ? (
        <div className="flex items-center gap-1">
          <Switch label="Aktiv" checked={cue.enabled} onCheckedChange={(enabled) => void change((l) => patchCue(l, layer, item, { enabled }))} />
          <IconButton size="sm" label={`Ziel für „${title}“ (${where}) neu wählen`} onClick={onEdit}>
            <Pencil className="size-3.5" aria-hidden />
          </IconButton>
          {own ? (
            <IconButton
              size="sm"
              label={item.base ? `„${title}“ (${where}) auf das Skript zurücksetzen` : `Platzierung von „${title}“ (${where}) entfernen`}
              onClick={() => void change((l) => removeCue(l, cue.id))}
            >
              {item.base ? <RotateCcw className="size-3.5" aria-hidden /> : <Trash2 className="size-3.5" aria-hidden />}
            </IconButton>
          ) : null}
        </div>
      ) : !cue.enabled ? (
        <Badge>Abgeschaltet</Badge>
      ) : null}
    </li>
  )
}

function ResourceRow({
  r,
  data,
  layer,
  editable,
  change,
  openDialog,
}: {
  r: AudioResource
  data: CueOverview
  layer: CueLayer
  editable: boolean
  change: Change
  openDialog: (s: DialogState) => void
}) {
  const player = usePlayer()
  const rule = effectiveRule(data, layer, r)
  const own = data.layers[layer].rules[r.id]?.placement ?? null
  // Was gälte ohne eigene Angabe dieser Ebene?
  const inherited = effectiveRule({ ...data, layers: { ...data.layers, [layer]: { ...data.layers[layer], rules: {} } } }, layer, r)
  const cues = effectiveCues(data, layer).filter((c) => c.cue.resource_id === r.id)
  const uses = data[layer].uses.filter((u) => u.resource_id === r.id)
  const count = uses.reduce((a, u) => a + u.count, 0)
  const ruleUse = uses.find((u) => u.key === `default:${r.id}`)
  const perChapter = ['chapter_start', 'chapter_end', 'between'].includes(rule.placement)
  const written = data.structure.filter((c) => !c.empty)
  const chapters = rule.placement === 'between' ? written.slice(0, -1) : written
  const off = !r.enabled || rule.excluded
  const setSkip = (sid: string, play: boolean) =>
    void change((l, d) => {
      const now = effectiveRule(d, layer, r).skip
      return withRule(l, r.id, { skip: play ? now.filter((s) => s !== sid) : [...now, sid] })
    })
  return (
    <li className={cn('space-y-3 rounded-xl border border-line bg-surface-1 p-3', off && 'opacity-80')} data-testid="cue-resource" aria-label={r.title}>
      <div className="flex flex-wrap items-center gap-2">
        <IconButton
          size="sm"
          variant="secondary"
          label={`Original „${r.title}“ anhören`}
          disabled={r.file_missing || r.status === 'error'}
          onClick={() => player.load(resourceTrack(r), { autoplay: true })}
        >
          <Play className="size-3.5" aria-hidden />
        </IconButton>
        <div className="min-w-0 flex-1 basis-36">
          <h4 className="font-semibold break-words">{r.title}</h4>
          <p className="text-xs text-muted">Dauer {formatPrecise(r.duration_s)}</p>
        </div>
        <Badge tone={count ? 'success' : 'neutral'}>{count ? `${count}-mal eingeplant` : 'Nicht eingeplant'}</Badge>
        {editable && r.enabled ? (
          <Switch
            label={layer === 'production' ? 'In dieser Produktion' : 'In dieser Fassung'}
            checked={!rule.excluded}
            onCheckedChange={(v) =>
              void change((l, d) => {
                const free = withRule(l, r.id, { excluded: null })
                // Nur festhalten, was von der Vorgabe darunter abweicht
                const below = effectiveRule({ ...d, layers: { ...d.layers, [layer]: free } }, layer, r).excluded
                return below === !v ? free : withRule(l, r.id, { excluded: !v })
              })
            }
          />
        ) : null}
      </div>
      {!r.enabled ? <p className="text-xs text-muted">In Schritt 1 abgeschaltet.</p> : null}
      {!off ? (
        <>
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Regel" className="min-w-0 flex-1 basis-full sm:basis-52">
              {({ id }) => (
                <Select
                  id={id}
                  value={own ?? ''}
                  disabled={!editable}
                  onChange={(e) => void change((l) => withRule(l, r.id, { placement: (e.target.value || null) as Placement | null }))}
                  data-testid="cue-rule"
                >
                  <option value="">
                    {inherited.placementOrigin === 'script' ? 'Wie im Skript' : 'Projektvorgabe'}: {PLACEMENT_LABEL[inherited.placement]}
                  </option>
                  {PLACEMENTS.map((p) => (
                    <option key={p} value={p}>
                      {PLACEMENT_LABEL[p]}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <span className="pb-2">
              <OriginBadge origin={rule.placementOrigin} />
            </span>
          </div>
          {ruleUse?.inactive_reason ? <p className="text-xs text-muted">{ruleUse.inactive_reason}</p> : null}
          {perChapter && chapters.length > 1 ? (
            <details className="text-sm">
              <summary className="cursor-pointer text-muted hover:text-fg">
                Kapitel auswählen
                {rule.skip.length ? ` (${chapters.filter((c) => !rule.skip.includes(c.sid)).length} von ${chapters.length})` : ' (alle)'}
              </summary>
              <div className="mt-2 grid gap-2 sm:grid-cols-2">
                {chapters.map((c) => (
                  <Checkbox
                    key={c.sid}
                    disabled={!editable}
                    checked={!rule.skip.includes(c.sid)}
                    onCheckedChange={(v) => setSkip(c.sid, v)}
                    label={`${c.idx + 1}. ${c.title}`}
                  />
                ))}
              </div>
            </details>
          ) : null}
          {cues.length ? (
            <ul className="space-y-1.5" aria-label={`Einzelplatzierungen von ${r.title}`}>
              {cues.map((item) => (
                <CueRow
                  key={item.key}
                  item={item}
                  data={data}
                  layer={layer}
                  editable={editable}
                  title={r.title}
                  change={change}
                  onEdit={() => openDialog({ initial: { resourceId: r.id, scope: item.cue.scope, targets: [item.cue.target_sid] }, editing: item })}
                />
              ))}
            </ul>
          ) : null}
          {editable ? (
            <Button
              size="sm"
              variant="ghost"
              icon={<Plus className="size-3.5" aria-hidden />}
              onClick={() => openDialog({ initial: { resourceId: r.id }, editing: null })}
              data-testid="add-placement"
            >
              Platzierung hinzufügen
            </Button>
          ) : null}
        </>
      ) : null}
    </li>
  )
}

function Problems({
  problems,
  projectId,
  data,
  layer,
  editable,
  change,
  openDialog,
}: {
  problems: CueProblem[]
  projectId: string
  data: CueOverview
  layer: CueLayer
  editable: boolean
  change: Change
  openDialog: (s: DialogState) => void
}) {
  const navigate = useNavigate()
  if (!problems.length) return null
  const cues = effectiveCues(data, layer)
  return (
    <div className="space-y-2" data-testid="cue-problems">
      {problems.map((p, i) => {
        const item = p.code === 'stale' ? cues.find((c) => c.key === `cue:${p.cue_id}`) : undefined
        return (
          <Notice key={`${p.code}-${p.resource_id}-${p.cue_id ?? i}`} tone={p.blocking ? 'warning' : 'info'} icon={<AlertTriangle className="size-4" aria-hidden />} title={p.message}>
            <p>{p.hint}</p>
            {editable ? (
              <div className="mt-2 flex flex-wrap gap-2">
                {item ? (
                  <>
                    <Button
                      size="sm"
                      onClick={() => openDialog({ initial: { resourceId: item.cue.resource_id, scope: item.cue.scope, targets: [] }, editing: item })}
                      data-testid="reassign-cue"
                    >
                      Ziel neu wählen
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        void change((l) =>
                          // Platzierungen des Skripts lassen sich in Schritt 7 nur abschalten
                          item.origin === layer && !item.base ? removeCue(l, item.cue.id) : patchCue(l, layer, item, { enabled: false }),
                        )
                      }
                    >
                      {item.origin === layer && !item.base ? 'Platzierung entfernen' : 'Platzierung abschalten'}
                    </Button>
                  </>
                ) : p.blocking ? (
                  <>
                    <Button size="sm" onClick={() => navigate(stepPath(projectId, 1))}>
                      Zu Schritt 1
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => void change((l) => withRule(l, p.resource_id, { excluded: true }))} data-testid="exclude-resource">
                      {layer === 'production' ? 'Von dieser Produktion ausschließen' : 'In dieser Fassung nicht verwenden'}
                    </Button>
                  </>
                ) : null}
              </div>
            ) : null}
          </Notice>
        )
      })}
    </div>
  )
}

function InsertRow({
  entry,
  chapter,
  projectId,
  versionId,
  layer,
  editable,
  change,
}: {
  entry: InsertEntry
  chapter: SequenceChapter
  projectId: string
  versionId: string
  layer: CueLayer
  editable: boolean
  change: Change
}) {
  const keys = anchorKeys(chapter, entry.anchor)
  const at = keys.indexOf(entry.key)
  const move = (dir: -1 | 1) => void change((l) => moveAtAnchor(l, entry.scope, entry.anchor, keys, entry.key, dir))
  return (
    <li className="flex flex-wrap items-center gap-2 rounded-lg border border-accent/30 bg-accent-soft/50 px-3 py-2" data-testid="sequence-insert">
      <Music2 className="size-4 shrink-0 text-accent-text" aria-hidden />
      <div className="min-w-0 flex-1 basis-44">
        <p className="text-sm font-semibold break-words">{entry.title}</p>
        <p className="text-xs text-muted">
          {SCOPE_LABEL[entry.scope]} · ab ca. {formatClock(entry.start)} · {formatPrecise(entry.duration)} · {ORIGIN_LABEL[entry.origin]}
        </p>
      </div>
      {editable && keys.length > 1 ? (
        <div className="flex">
          <IconButton size="sm" label={`${entry.title} früher abspielen`} disabled={at === 0} onClick={() => move(-1)}>
            <ArrowUp className="size-4" aria-hidden />
          </IconButton>
          <IconButton size="sm" label={`${entry.title} später abspielen`} disabled={at === keys.length - 1} onClick={() => move(1)}>
            <ArrowDown className="size-4" aria-hidden />
          </IconButton>
        </div>
      ) : null}
      <BoundaryPreview projectId={projectId} versionId={versionId} entry={entry} scriptOnly={layer === 'script'} />
    </li>
  )
}

function Sequence({
  data,
  projectId,
  layer,
  editable,
  change,
}: {
  data: CueOverview
  projectId: string
  layer: CueLayer
  editable: boolean
  change: Change
}) {
  const result = data[layer]
  if (!result.sequence.length) return <p className="text-sm text-muted">Diese Fassung enthält noch keinen gesprochenen Text.</p>
  return (
    <ol className="space-y-2" aria-label="Abspielfolge nach Kapiteln" data-testid="sequence">
      {result.sequence.map((c) => {
        const inserts = c.entries.filter((e) => e.kind === 'insert').length
        return (
          <li key={c.sid}>
            <details open={result.sequence.length <= 5} className="rounded-xl border border-line p-3">
              <summary className="cursor-pointer text-sm">
                <span className="font-semibold">
                  {c.idx + 1}. {c.title}
                </span>
                <span className="text-muted">
                  {' '}
                  · ab ca. {formatClock(c.start)} · ca. {formatDuration(c.duration)}
                  {inserts ? ` · ${plural(inserts, 'Einspielung', 'Einspielungen')}` : ''}
                </span>
              </summary>
              <ol className="mt-3 space-y-1.5">
                {c.entries.map((e, i) =>
                  e.kind === 'insert' ? (
                    <InsertRow
                      key={`${e.key}@${e.anchor}`}
                      entry={e}
                      chapter={c}
                      projectId={projectId}
                      versionId={data.version.id}
                      layer={layer}
                      editable={editable}
                      change={change}
                    />
                  ) : (
                    <li key={`text-${i}`} className="rounded-lg bg-surface-2 px-3 py-2 text-xs text-muted">
                      <span className="font-medium text-fg">Gesprochener Text</span> · {plural(e.blocks, 'Abschnitt', 'Abschnitte')} · ca.{' '}
                      {formatDuration(e.duration)}
                      <span className="block truncate">{e.first}</span>
                    </li>
                  ),
                )}
              </ol>
            </details>
          </li>
        )
      })}
    </ol>
  )
}

/** Umfang der Einspielungen in Worten. */
function Summary({ data, layer }: { data: CueOverview; layer: CueLayer }) {
  const r = data[layer]
  return (
    <p className="text-sm text-muted" data-testid="cue-summary" aria-live="polite">
      {r.count
        ? `${plural(r.count, 'Einspielung', 'Einspielungen')} · zusätzlich ${formatDuration(r.added_seconds)} und ca. ${formatBytes(r.added_bytes)} Speicher. Zeiten sind geschätzt, bis der Text vertont ist.`
        : 'Keine Einspielungen eingeplant.'}
    </p>
  )
}

/**
 * Platzierung der Audioressourcen: in Schritt 5 für die Skriptfassung, in Schritt 7 als Übersteuerung für die
 * Produktion. Einspielungen sind eigene, nicht gesprochene Einträge – sie stehen nie im Text.
 */
export function CuePanel({
  projectId,
  versionId,
  layer,
  editable = true,
}: {
  projectId: string
  versionId: string
  layer: CueLayer
  editable?: boolean
}) {
  const navigate = useNavigate()
  const lib = useQuery({ queryKey: resourceKeys.list(projectId), queryFn: () => resourceApi.list(projectId) })
  const cues = useCueOverview(projectId, versionId)
  const { change, error, retry, discard } = useCueLayer(projectId, versionId, layer)
  const [dialog, setDialog] = useState<DialogState | null>(null)
  const [reset, setReset] = useState(false)
  const data = cues.data
  const resources = lib.data?.resources ?? []
  const production = layer === 'production'
  const saveError = error ? (
    <ErrorBox compact message={`Änderung nicht gespeichert: ${error.message}`} hint={error.hint} onRetry={retry} onDiscard={discard} />
  ) : null
  const heading = production ? 'Audioressourcen & Abspielreihenfolge' : 'Audioressourcen'
  const titleId = `cue-panel-${layer}`

  let body
  if (cues.error || lib.error) {
    body = <ErrorBox error={cues.error ?? lib.error} onRetry={() => void Promise.all([cues.refetch(), lib.refetch()])} />
  } else if (!data || !lib.data) {
    body = <Spinner label="Audioressourcen werden geladen …" />
  } else if (!resources.length) {
    body = (
      <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
        <p className="min-w-0 flex-1 basis-60">Keine Intros, Titelmusik oder Trenner vorhanden. Sie sind freiwillig und werden in Schritt 1 hochgeladen.</p>
        <Button size="sm" variant="ghost" onClick={() => navigate(stepPath(projectId, 1))}>
          Zu Schritt 1
        </Button>
      </div>
    )
  } else {
    const state = data.layers[layer]
    const skipped = production && state.skip_all
    body = (
      <div className="space-y-4">
        {production ? (
          <Checkbox
            label="Ohne zusätzliche Audioressourcen produzieren"
            checked={state.skip_all}
            onCheckedChange={(skip_all) => void change((l) => ({ ...l, skip_all }))}
            testId="without-resources"
          />
        ) : null}
        {skipped ? (
          <p className="text-sm text-muted">Alle Platzierungen bleiben gespeichert, werden in dieser Produktion aber nicht abgespielt.</p>
        ) : (
          <>
            <Summary data={data} layer={layer} />
            <Problems problems={data[layer].problems} projectId={projectId} data={data} layer={layer} editable={editable} change={change} openDialog={setDialog} />
            <ul className="space-y-2" aria-label="Audioressourcen und ihre Platzierung">
              {resources.map((r) => (
                <ResourceRow key={r.id} r={r} data={data} layer={layer} editable={editable} change={change} openDialog={setDialog} />
              ))}
            </ul>
            <details open={production} className="space-y-3">
              <summary className="flex cursor-pointer items-center gap-2 text-sm font-semibold">
                <ListOrdered className="size-4 text-accent-text" aria-hidden /> Abspielfolge (Zeiten geschätzt)
              </summary>
              <p className="text-xs text-muted">
                Gleiche Stelle, mehrere Dateien: mit den Pfeilen ordnen. An einer Kapitelgrenze gilt: Kapitelende, dann „Zwischen den Kapiteln“,
                dann Kapitelanfang. Die Originale bleiben unverändert; MP3 und M4B komprimieren verlustbehaftet, bitgenau am nächsten ist der
                WAV-Master.
              </p>
              <Sequence data={data} projectId={projectId} layer={layer} editable={editable} change={change} />
            </details>
            {editable && hasOverrides(state) ? (
              <Button size="sm" variant="ghost" icon={<RotateCcw className="size-3.5" aria-hidden />} onClick={() => setReset(true)}>
                {production ? 'Änderungen aus Schritt 7 zurücksetzen' : 'Alle Angaben dieser Fassung zurücksetzen'}
              </Button>
            ) : null}
          </>
        )}
        {dialog ? (
          <PlacementDialog
            open
            onOpenChange={(o) => !o && setDialog(null)}
            data={data}
            resources={resources}
            initial={dialog.initial}
            editing={dialog.editing}
            onSubmit={(d) =>
              void change((l) =>
                dialog.editing
                  ? patchCue(l, layer, dialog.editing, { scope: d.scope, target_sid: d.targets[0] ?? null })
                  : addCues(l, d.resourceId, d.scope, d.targets),
              )
            }
          />
        ) : null}
        <ConfirmDialog
          open={reset}
          onOpenChange={setReset}
          title="Angaben zurücksetzen?"
          confirmLabel="Zurücksetzen"
          danger
          onConfirm={() => change((l) => ({ ...l, rules: {}, order: {}, cues: [] }))}
        >
          <p>
            {production
              ? 'Alle Übersteuerungen dieser Produktion werden verworfen. Es gelten wieder die Angaben aus dem Skript und die Projektvorgaben.'
              : 'Alle Regeln, Einzelplatzierungen und Reihenfolgen dieser Fassung werden verworfen. Es gelten wieder die Projektvorgaben.'}
          </p>
        </ConfirmDialog>
      </div>
    )
  }

  const intro = production
    ? 'Prüfe, wo Intros, Titelmusik, Trenner und Outros laufen. Änderungen hier gelten nur für die Produktion und haben Vorrang vor Skript und Projektvorgabe.'
    : 'Lege fest, wo Intros, Titelmusik, Trenner und Outros in dieser Fassung laufen. Sie werden nicht gesprochen und zählen nicht zum Text.'
  if (production) {
    return (
      <section className="space-y-3 rounded-2xl border border-line bg-surface-1 p-4" aria-labelledby={titleId} data-testid="cue-panel">
        <h2 id={titleId} className="flex items-center gap-2 font-display text-lg font-semibold">
          <Music2 className="size-5 text-accent-text" aria-hidden /> {heading}
        </h2>
        <p className="text-sm text-muted">{intro}</p>
        {saveError}
        {body}
      </section>
    )
  }
  const problems = data?.script.problems.filter((p) => p.blocking).length ?? 0
  return (
    <section aria-labelledby={titleId} data-testid="cue-panel">
      <details className="rounded-2xl border border-line bg-surface-1 p-4">
        <summary className="cursor-pointer" data-testid="cue-panel-toggle">
          <span className="inline-flex flex-wrap items-center gap-2 align-middle">
            <Music2 className="size-5 text-accent-text" aria-hidden />
            <h2 id={titleId} className="font-display text-lg font-semibold">
              {heading}
            </h2>
            {data ? <span className="text-sm text-muted">{plural(data.script.count, 'Einspielung', 'Einspielungen')}</span> : null}
            {problems ? <Badge tone="warning">{plural(problems, 'Hinweis', 'Hinweise')}</Badge> : null}
          </span>
        </summary>
        <div className="mt-3 space-y-3">
          <p className="text-sm text-muted">{intro}</p>
          {!editable ? <p className="text-sm text-muted">Diese Fassung ist schreibgeschützt. Für die Produktion lässt sich alles in Schritt 7 anpassen.</p> : null}
          {saveError}
          {body}
        </div>
      </details>
    </section>
  )
}
