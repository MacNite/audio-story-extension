import { ArrowRight, Eraser, Link2, Play, Scissors } from 'lucide-react'
import { useState } from 'react'
import { errorCode } from '../../../../api/client'
import type { AssignPart, Role, Speaker, SpeakerMode, TimelineSegment } from '../../../../api/types'
import { Button } from '../../../../components/ui/Button'
import { ErrorBox, Notice } from '../../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select } from '../../../../components/ui/Field'
import { parseClock, plural } from '../../../../lib/format'
import { buildChanges, EMPTY_FORM, type AssignForm, type Built } from './assignForm'
import { formatTimecode, partText, statusText, type Cast, type Quick } from './editorLogic'
import { PartPicker } from './PartPicker'

export interface Selection {
  /** Betroffene Abschnitte in zeitlicher Reihenfolge (auch angeschnittene) */
  segments: TimelineSegment[]
  parts: AssignPart[]
  pending: { id: string; from?: number; to?: number }[]
  start: number
  end: number
  /** Summe der ausgewählten Sekunden */
  seconds: number
  contiguous: boolean
  marked: boolean
  /** Zeitbereich ohne zuordenbaren Text */
  textless: boolean
}

function TimeInput({ label, value, onCommit }: { label: string; value: number; onCommit: (t: number) => void }) {
  const [raw, setRaw] = useState<string | null>(null)
  const bad = raw != null && parseClock(raw) == null
  const commit = () => {
    const t = raw == null ? null : parseClock(raw)
    if (raw != null && t == null) return
    setRaw(null)
    if (t != null) onCommit(t)
  }
  return (
    <label className="flex items-center gap-1.5 text-xs text-muted">
      {label}
      <Input
        value={raw ?? formatTimecode(value)}
        aria-invalid={bad || undefined}
        onChange={(e) => setRaw(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit()
          if (e.key === 'Escape') setRaw(null)
        }}
        className="w-32 py-1 tabular-nums"
        inputMode="decimal"
      />
    </label>
  )
}

/** Auswahl prüfen und zuordnen. */
export function Inspector({
  selection,
  speakers,
  roles,
  cast,
  mode,
  quick,
  locked,
  busy,
  error,
  saved,
  position,
  onRange,
  onPart,
  onPlay,
  onApply,
  onClear,
}: {
  selection: Selection | null
  speakers: Speaker[]
  roles: Role[]
  cast: Cast
  mode: SpeakerMode
  quick: Quick[]
  /** Grund, warum gerade nicht geschrieben werden kann */
  locked: string | null
  busy: boolean
  error: unknown
  /** Zählt erfolgreiche Zuordnungen – leert danach die Eingaben */
  saved: number
  position: () => number | null
  onRange: (a: number, b: number) => void
  onPart: (p: AssignPart) => void
  onPlay: () => void
  onApply: (b: Pick<Built, 'speaker' | 'role' | 'link'>, next: boolean) => void
  onClear: () => void
}) {
  const [form, setForm] = useState<AssignForm>(EMPTY_FORM)
  const [seen, setSeen] = useState(saved)
  const [picking, setPicking] = useState<string | null>(null)
  const [last, setLast] = useState<{ built: Pick<Built, 'speaker' | 'role' | 'link'>; next: boolean } | null>(null)
  if (seen !== saved) {
    setSeen(saved)
    setForm(EMPTY_FORM)
    setPicking(null)
  }
  const set = (p: Partial<AssignForm>) => setForm((f) => ({ ...f, ...p }))
  const one = mode === 'one_to_one'

  if (!selection)
    return (
      <section aria-label="Auswahl" className="rounded-xl border border-dashed border-line-strong p-5 text-sm text-muted" data-testid="editor-inspector">
        <p className="font-semibold text-fg">Nichts ausgewählt</p>
        <p className="mt-1">
          Klicke einen Abschnitt an oder ziehe über die Audiospur. Danach ordnest du die Stelle hier einem Sprecher oder einer Rolle zu.
        </p>
      </section>
    )

  const { segments, parts, pending } = selection
  const single = segments.length === 1 ? segments[0] : null
  const partOf = (id: string) => parts.find((p) => p.segment_id === id)
  const built = buildChanges(form, mode, cast)
  const cuts = parts.reduce((n, p) => n + Number(p.from_char != null) + Number(p.to_char != null), 0)
  const linkAsk = errorCode(error) === 'link_required'
  const openPart = pending[0] ? segments.find((s) => s.id === pending[0].id) : undefined
  const picked = picking && single?.id === picking && !partOf(picking) ? single : undefined
  const can = !locked && !busy && !selection.textless && !pending.length && segments.length > 0
  const apply = (b: Pick<Built, 'speaker' | 'role' | 'link'>, next: boolean) => {
    setLast({ built: b, next })
    onApply(b, next)
  }
  const submit = (next: boolean) => {
    if (can && !built.problem) apply(built, next)
  }
  const onEnter = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter') submit(true)
  }
  const steps = [cuts ? 'teilen' : null, !one && built.link ? 'verknüpfen' : null, 'zuordnen'].filter((x) => x !== null)
  /** „Teilen, verknüpfen und zuordnen“ – die Schaltfläche nennt, was wirklich passiert */
  const phrase = (list: string[]) => {
    const text = list.length > 1 ? `${list.slice(0, -1).join(', ')} und ${list.at(-1)}` : list[0]
    return text.charAt(0).toUpperCase() + text.slice(1)
  }
  const roleless = speakers.filter((s) => !(cast.rolesOf.get(s.id) ?? []).length)
  const free = roles.filter((r) => !(cast.speakersOf.get(r.id) ?? []).length)
  const states = [...new Set(segments.map((s) => statusText(s, cast)))]
  const needsPartner = one && form.speaker !== '' && form.speaker !== 'new' && (form.speaker.startsWith('r:') || roleless.some((s) => s.id === form.speaker))

  return (
    <section aria-label="Auswahl bearbeiten" className="space-y-4 rounded-xl border border-line bg-surface-1 p-4" data-testid="editor-inspector">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <p className="text-sm font-semibold" data-testid={selection.marked ? 'timeline-selection' : 'selection-summary'} aria-live="polite">
          {selection.marked
            ? `${segments.length} markiert`
            : selection.textless
              ? 'Zeitbereich ohne Text'
              : parts.length
                ? `Teil von ${plural(segments.length, 'Abschnitt', 'Abschnitten')}`
                : plural(segments.length, 'Abschnitt', 'Abschnitte')}{' '}
          <span className="font-normal text-muted tabular-nums">· {selection.seconds.toLocaleString('de-DE', { maximumFractionDigits: 2 })} s</span>
        </p>
        {selection.contiguous ? (
          <div className="flex flex-wrap items-center gap-3">
            <TimeInput key={`a${selection.start}`} label="von" value={selection.start} onCommit={(t) => t < selection.end && onRange(t, selection.end)} />
            <TimeInput key={`b${selection.end}`} label="bis" value={selection.end} onCommit={(t) => t > selection.start && onRange(selection.start, t)} />
          </div>
        ) : (
          <p className="text-xs text-muted">Nicht zusammenhängend – „Auswahl hören“ spielt nur die markierten Abschnitte nacheinander.</p>
        )}
      </div>

      {selection.textless ? (
        <Notice tone="info" testId="textless-hint">
          In diesem Bereich liegt keine Textpassage. Du kannst ihn anhören, aber nicht zuordnen – Zuordnungen gehören immer zu vorhandenem Text.
        </Notice>
      ) : (
        <div className="hw-scroll max-h-44 space-y-1.5 overflow-y-auto rounded-lg bg-surface-2 p-3 text-sm" data-testid="selection-text">
          {segments.slice(0, 40).map((s) => {
            const p = partOf(s.id)
            return (
              <p key={s.id} className="break-words">
                {p ? (
                  <>
                    <span className="text-subtle">{[...s.text].slice(0, p.from_char ?? 0).join('')}</span>
                    <mark className="rounded bg-accent-soft px-0.5 text-fg">{partText(s.text, p)}</mark>
                    <span className="text-subtle">{p.to_char != null ? [...s.text].slice(p.to_char).join('') : ''}</span>
                  </>
                ) : (
                  s.text
                )}
              </p>
            )
          })}
          {segments.length > 40 ? <p className="text-muted">… und {plural(segments.length - 40, 'weiterer Abschnitt', 'weitere Abschnitte')}</p> : null}
        </div>
      )}
      {states.length ? (
        <p className="text-xs text-muted" data-testid="selection-status">
          Bisher: {states.slice(0, 3).join(' · ')}
          {states.length > 3 ? ` · … (${states.length} verschiedene)` : ''}
        </p>
      ) : null}
      {segments.some((s) => s.overlap) ? (
        <p className="text-xs text-warning">Hier sprechen mehrere gleichzeitig. Zuordnen lässt sich nur eine Stimme – bitte prüfen.</p>
      ) : null}
      {cuts ? (
        <Notice tone="info" icon={<Scissors className="size-4" aria-hidden />} testId="cut-notice">
          Beim Zuordnen {cuts === 1 ? 'wird an 1 Stelle' : `wird an ${cuts} Stellen`} geteilt. Der übrige Text behält seine bisherige Zuordnung.
        </Notice>
      ) : null}
      {openPart ? (
        <PartPicker
          key={openPart.id}
          segment={openPart}
          from={pending[0].from}
          to={pending[0].to}
          position={position}
          onDone={onPart}
          onCancel={onClear}
        />
      ) : picked ? (
        <PartPicker
          key={picked.id}
          segment={picked}
          position={position}
          onDone={(p) => {
            setPicking(null)
            onPart(p)
          }}
          onCancel={() => setPicking(null)}
        />
      ) : single && !parts.length && /\s/.test(single.text.trim()) ? (
        <Button size="sm" variant="ghost" icon={<Scissors className="size-3.5" aria-hidden />} onClick={() => setPicking(single.id)}>
          Nur einen Teil zuordnen …
        </Button>
      ) : null}

      {one ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Sprecher / Rolle">
            {({ id }) => (
              <Select id={id} value={form.speaker} onChange={(e) => set({ speaker: e.target.value, role: '' })} data-testid="pick-speaker">
                <option value="">Auswählen …</option>
                <option value="new">+ Neu anlegen …</option>
                {speakers.map((s) => {
                  const r = cast.rolesOf.get(s.id)?.[0]
                  return (
                    <option key={s.id} value={s.id}>
                      {!r ? `${s.name} (noch ohne Rolle)` : r.name === s.name ? s.name : `${s.name} / ${r.name}`}
                    </option>
                  )
                })}
                {free.length ? (
                  <optgroup label="Rollen ohne Sprecher">
                    {free.map((r) => (
                      <option key={r.id} value={`r:${r.id}`}>
                        {r.name}
                      </option>
                    ))}
                  </optgroup>
                ) : null}
              </Select>
            )}
          </Field>
          {form.speaker === 'new' ? (
            <Field label="Name">
              {({ id }) => (
                <Input id={id} autoFocus value={form.speakerName} maxLength={120} onChange={(e) => set({ speakerName: e.target.value })} onKeyDown={onEnter} data-testid="new-speaker-name" />
              )}
            </Field>
          ) : null}
          {needsPartner ? (
            <Field label={form.speaker.startsWith('r:') ? 'Gesprochen von' : 'Rolle dazu'}>
              {({ id }) => (
                <Select id={id} value={form.role} onChange={(e) => set({ role: e.target.value })} data-testid="pick-partner">
                  <option value="">{form.speaker.startsWith('r:') ? 'Auswählen …' : 'Noch offen lassen'}</option>
                  <option value="new">+ Neu mit demselben Namen</option>
                  {(form.speaker.startsWith('r:') ? roleless : free).map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
          {form.speaker === 'new' || (needsPartner && form.role === 'new' && !form.speaker.startsWith('r:')) ? (
            <Checkbox checked={form.narrator} onCheckedChange={(narrator) => set({ narrator })} label="Ist der Erzähler" />
          ) : null}
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-2">
            <Field label="Sprecher">
              {({ id }) => (
                <Select id={id} value={form.speaker} onChange={(e) => set({ speaker: e.target.value })} data-testid="pick-speaker">
                  <option value="">Unverändert</option>
                  <option value="new">+ Neuer Sprecher …</option>
                  <option value="clear">Nicht zugeordnet</option>
                  {speakers.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            {form.speaker === 'new' ? (
              <Input aria-label="Name des neuen Sprechers" autoFocus placeholder="Name" value={form.speakerName} maxLength={120} onChange={(e) => set({ speakerName: e.target.value })} onKeyDown={onEnter} data-testid="new-speaker-name" />
            ) : null}
          </div>
          <div className="space-y-2">
            <Field label="Rolle">
              {({ id }) => (
                <Select id={id} value={form.role} onChange={(e) => set({ role: e.target.value })} data-testid="pick-role">
                  <option value="">Unverändert</option>
                  <option value="new">+ Neue Rolle …</option>
                  <option value="clear">Nicht zugeordnet</option>
                  {roles.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                      {r.kind === 'narrator' && r.name !== 'Erzähler' ? ' (Erzähler)' : ''}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            {form.role === 'new' ? (
              <>
                <Input aria-label="Name der neuen Rolle" placeholder="Name" value={form.roleName} maxLength={120} onChange={(e) => set({ roleName: e.target.value })} onKeyDown={onEnter} data-testid="new-role-name" />
                <Checkbox checked={form.narrator} onCheckedChange={(narrator) => set({ narrator })} label="Ist der Erzähler" />
              </>
            ) : null}
          </div>
        </div>
      )}

      {locked ? <Notice tone="warning">{locked}</Notice> : null}
      {error && linkAsk && last ? (
        <Notice
          tone="warning"
          title="Neue Verknüpfung"
          testId="link-required"
          icon={<Link2 className="size-4" aria-hidden />}
          action={
            <Button size="sm" variant="primary" disabled={!can} loading={busy} onClick={() => apply({ ...last.built, link: true }, last.next)}>
              Verknüpfen und zuordnen
            </Button>
          }
        >
          {error instanceof Error ? error.message : null} Oder wähle eine andere Rolle bzw. „Nicht zugeordnet“.
        </Notice>
      ) : error ? (
        <ErrorBox error={error} compact onRetry={last && can ? () => apply(last.built, last.next) : undefined} />
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button variant="primary" iconRight={<ArrowRight className="size-4" aria-hidden />} disabled={!can || !!built.problem} loading={busy} onClick={() => submit(true)} data-testid="assign-next">
          {phrase([...steps, 'weiter'])}
        </Button>
        <Button disabled={!can || !!built.problem} onClick={() => submit(false)} title={built.problem ?? undefined} data-testid="assign">
          {phrase(steps)}
        </Button>
        <Button icon={<Play className="size-4" aria-hidden />} onClick={onPlay} data-testid="play-selection">
          Auswahl hören
        </Button>
        <Button
          variant="ghost"
          icon={<Eraser className="size-4" aria-hidden />}
          disabled={!can}
          onClick={() => apply({ speaker: { action: 'clear' }, role: { action: 'clear' }, link: false }, false)}
          data-testid="clear-assignment"
        >
          Zuordnung entfernen
        </Button>
      </div>
      {quick.length ? (
        <div className="space-y-1.5" data-testid="quick-assign">
          <p className="text-xs font-semibold text-muted">Schnell zuordnen und weiter (Tasten 1–9)</p>
          <div className="hw-scroll flex max-h-32 flex-wrap gap-1.5 overflow-y-auto">
            {quick.map((q, i) => (
              <button
                key={q.key}
                type="button"
                disabled={!can}
                onClick={() => apply({ speaker: q.speaker, role: one ? { action: 'keep' } : q.role, link: false }, true)}
                className="inline-flex min-h-9 max-w-64 items-center gap-1.5 rounded-lg border border-line-strong bg-surface-2 px-2.5 text-xs font-medium hover:bg-surface-3 disabled:opacity-50"
              >
                {i < 9 ? <kbd className="rounded border border-line-strong px-1 text-[0.65rem] text-muted">{i + 1}</kbd> : null}
                <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: q.color }} aria-hidden />
                <span className="truncate">{q.label}</span>
              </button>
            ))}
          </div>
        </div>
      ) : null}
    </section>
  )
}
