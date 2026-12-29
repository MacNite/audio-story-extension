import { useState } from 'react'
import type { AudioResource, CueOverview, CueScope } from '../../../api/resources'
import { Button } from '../../../components/ui/Button'
import { Dialog } from '../../../components/ui/Dialog'
import { Checkbox, Field, Select } from '../../../components/ui/Field'
import { SCOPE_LABEL, targetKind, type EffectiveCue } from './cueLogic'

export interface PlacementDraft {
  resourceId: string
  scope: CueScope
  targets: (string | null)[]
}

const SCOPES = Object.keys(SCOPE_LABEL) as CueScope[]

function PlacementForm({
  data,
  resources,
  initial,
  editing,
  onSubmit,
  onClose,
}: {
  data: CueOverview
  resources: AudioResource[]
  initial: Partial<PlacementDraft>
  editing: EffectiveCue | null
  onSubmit: (draft: PlacementDraft) => void
  onClose: () => void
}) {
  const [resourceId, setResourceId] = useState(initial.resourceId ?? resources[0]?.id ?? '')
  const [scope, setScope] = useState<CueScope>(initial.scope ?? 'chapter_start')
  const [targets, setTargets] = useState<string[]>((initial.targets ?? []).filter((t): t is string => !!t))
  const kind = targetKind(scope)
  const chapters = data.structure.filter((c) => !c.empty)
  const withBlock = kind === 'block' ? chapters.find((c) => c.blocks.some((b) => b.sid === targets[0])) : undefined
  const [chapterSid, setChapterSid] = useState(withBlock?.sid ?? chapters[0]?.sid ?? '')

  // Nach dem letzten Kapitel folgt kein weiteres – dort gibt es kein „dazwischen“
  const chapterOptions = (scope === 'between' ? chapters.slice(0, -1) : chapters).map((c) => ({ id: c.sid, label: `${c.idx + 1}. ${c.title}` }))
  const sceneOptions = chapters.flatMap((c) =>
    c.scenes.filter((s) => !s.empty).map((s) => ({ id: s.id, label: `${c.idx + 1}. ${c.title} · ${s.label}` })),
  )
  const blockOptions = (chapters.find((c) => c.sid === chapterSid)?.blocks ?? []).map((b, i) => ({ id: b.sid, label: `${i + 1}. ${b.label}` }))
  const options = kind === 'chapter' ? chapterOptions : kind === 'scene' ? sceneOptions : kind === 'block' ? blockOptions : []
  const chosen = targets.filter((t) => options.some((o) => o.id === t))
  const single = !!editing || kind === 'block'
  const valid = !!resourceId && (kind === 'none' || chosen.length > 0)
  const submit = () => {
    if (!valid) return
    onSubmit({ resourceId, scope, targets: kind === 'none' ? [null] : chosen })
    onClose()
  }
  const targetLabel = kind === 'chapter' ? 'Kapitel' : kind === 'scene' ? 'Szene' : 'Textabschnitt'
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      {!editing ? (
        <Field label="Audioressource">
          {({ id }) => (
            <Select id={id} value={resourceId} onChange={(e) => setResourceId(e.target.value)} data-testid="placement-resource">
              {resources.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.title}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      <Field label="Stelle">
        {({ id }) => (
          <Select id={id} value={scope} onChange={(e) => setScope(e.target.value as CueScope)} data-testid="placement-scope">
            {SCOPES.map((s) => (
              <option key={s} value={s}>
                {SCOPE_LABEL[s]}
              </option>
            ))}
          </Select>
        )}
      </Field>
      {kind === 'block' ? (
        <Field label="Kapitel">
          {({ id }) => (
            <Select id={id} value={chapterSid} onChange={(e) => setChapterSid(e.target.value)} data-testid="placement-chapter">
              {chapters.map((c) => (
                <option key={c.sid} value={c.sid}>
                  {c.idx + 1}. {c.title}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      {kind !== 'none' && !options.length ? (
        <p className="text-sm text-warning">
          {kind === 'scene' ? 'Diese Fassung ist nicht in Szenen gegliedert.' : 'Dafür gibt es in dieser Fassung keine passende Stelle.'}
        </p>
      ) : null}
      {kind !== 'none' && options.length && single ? (
        <Field label={targetLabel}>
          {({ id }) => (
            <Select id={id} value={chosen[0] ?? ''} onChange={(e) => setTargets(e.target.value ? [e.target.value] : [])} data-testid="placement-target">
              <option value="">Bitte wählen …</option>
              {options.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
      ) : null}
      {kind !== 'none' && options.length && !single ? (
        <fieldset>
          <legend className="hw-label">{targetLabel} (eine oder mehrere)</legend>
          <div className="hw-scroll max-h-60 space-y-2 overflow-y-auto rounded-xl border border-line p-3">
            {options.map((o) => (
              <Checkbox
                key={o.id}
                label={o.label}
                checked={chosen.includes(o.id)}
                onCheckedChange={(v) => setTargets(v ? [...chosen, o.id] : chosen.filter((t) => t !== o.id))}
              />
            ))}
          </div>
        </fieldset>
      ) : null}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>
          Abbrechen
        </Button>
        <Button type="submit" variant="primary" disabled={!valid} data-testid="placement-submit">
          {editing ? 'Ziel übernehmen' : 'Platzieren'}
        </Button>
      </div>
    </form>
  )
}

/** Audioressource an einer Stelle platzieren oder das Ziel einer Platzierung neu wählen. */
export function PlacementDialog({
  open,
  onOpenChange,
  data,
  resources,
  initial = {},
  editing = null,
  onSubmit,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  data: CueOverview
  resources: AudioResource[]
  initial?: Partial<PlacementDraft>
  editing?: EffectiveCue | null
  onSubmit: (draft: PlacementDraft) => void
}) {
  const title = resources.find((r) => r.id === (editing?.cue.resource_id ?? initial.resourceId))?.title
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={editing ? 'Ziel neu wählen' : 'Audioressource platzieren'}
      description={editing && title ? `„${title}“` : 'Die Datei läuft an dieser Stelle vollständig und unverändert, zwischen den gesprochenen Teilen.'}
      testId="placement-dialog"
    >
      <PlacementForm data={data} resources={resources} initial={initial} editing={editing} onSubmit={onSubmit} onClose={() => onOpenChange(false)} />
    </Dialog>
  )
}
