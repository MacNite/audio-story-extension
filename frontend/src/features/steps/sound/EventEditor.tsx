import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Download, Globe2, Search, Unlink } from 'lucide-react'
import { useState } from 'react'
import {
  soundApi,
  type Anchor,
  type Candidate,
  type EventFields,
  type EventPatch,
  type EventType,
  type Occurrence,
  type PlanDetail,
  type Priority,
  type Reverb,
  type SearchResult,
  type SoundEvent,
  type SoundOverview,
} from '../../../api/sound'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { Dialog } from '../../../components/ui/Dialog'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select, Slider } from '../../../components/ui/Field'
import { useToast } from '../../../components/ui/Toast'
import { upsertJob } from '../../../hooks/useJobs'
import { formatBytes } from '../../../lib/format'
import { PreviewButton } from './PreviewButton'
import {
  ANCHOR_LABEL,
  EVENT_TYPE_LABEL,
  OCCURRENCE_LABEL,
  PRIORITY_LABEL,
  REVERB_LABEL,
  formatDb,
  formatPan,
  licenseTone,
  providerLabel,
  sceneLabel,
  type SceneGroup,
} from './soundLogic'

const ASCII = /^[A-Za-z0-9 ,.'-]*$/

interface FormState {
  description: string
  query_en: string
  alt_queries: string
  event_type: EventType
  occurrence: Occurrence
  priority: Priority
  block_sid: string
  end_block_sid: string
  sentence_index: string
  anchor: Anchor
  offset_s: string
  absolute_s: string
  duration_s: string
  gain_db: number
  pan: number
  fade_in_s: string
  fade_out_s: string
  loop: boolean
  trim_start_s: string
  trim_end_s: string
  reverb: Reverb
  duck: boolean
  muted: boolean
}

const sec = (ms: number | null | undefined) => (ms === null || ms === undefined ? '' : String(Math.round(ms / 10) / 100))
const ms = (s: string): number | null => {
  const v = Number.parseFloat(s.replace(',', '.'))
  return Number.isFinite(v) ? Math.round(v * 1000) : null
}

function initial(ev: SoundEvent | null, group: SceneGroup | null): FormState {
  return {
    description: ev?.description ?? '',
    query_en: ev?.query_en ?? '',
    alt_queries: (ev?.alt_queries ?? []).join(', '),
    event_type: ev?.event_type ?? 'effect',
    occurrence: ev?.occurrence ?? 'once',
    priority: ev?.priority ?? 'normal',
    block_sid: ev?.block_sid ?? group?.scene.blocks[0]?.sid ?? '',
    end_block_sid: ev?.end_block_sid ?? '',
    sentence_index: ev?.sentence_index === null || ev?.sentence_index === undefined ? '' : String(ev.sentence_index),
    anchor: ev?.anchor ?? 'after_block',
    offset_s: sec(ev?.offset_ms ?? 0),
    absolute_s: sec(ev?.absolute_ms),
    duration_s: sec(ev?.duration_ms),
    gain_db: ev?.gain_db ?? -6,
    pan: ev?.pan ?? 0,
    fade_in_s: sec(ev?.fade_in_ms ?? 0),
    fade_out_s: sec(ev?.fade_out_ms ?? 0),
    loop: ev?.loop ?? false,
    trim_start_s: sec(ev?.trim_start_ms ?? 0),
    trim_end_s: sec(ev?.trim_end_ms),
    reverb: ev?.reverb ?? 'none',
    duck: ev?.duck ?? true,
    muted: ev?.muted ?? false,
  }
}

/** Formular → Felder für den Server (nur gültige Werte; Leerfelder = „automatisch“). */
function formToFields(f: FormState): { fields: EventFields; clear: Pick<EventPatch, 'clear_end_block' | 'clear_duration' | 'clear_trim_end'> } {
  const fields: EventFields = {
    description: f.description.trim(),
    query_en: f.query_en.trim(),
    alt_queries: f.alt_queries
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
      .slice(0, 8),
    event_type: f.event_type,
    occurrence: f.occurrence,
    priority: f.priority,
    anchor: f.anchor,
    offset_ms: ms(f.offset_s) ?? 0,
    gain_db: f.gain_db,
    pan: f.pan,
    fade_in_ms: Math.max(0, ms(f.fade_in_s) ?? 0),
    fade_out_ms: Math.max(0, ms(f.fade_out_s) ?? 0),
    loop: f.loop,
    trim_start_ms: Math.max(0, ms(f.trim_start_s) ?? 0),
    reverb: f.reverb,
    duck: f.duck,
    muted: f.muted,
  }
  if (f.block_sid) fields.block_sid = f.block_sid
  if (f.end_block_sid) fields.end_block_sid = f.end_block_sid
  const si = Number.parseInt(f.sentence_index, 10)
  if (Number.isFinite(si) && si >= 0) fields.sentence_index = si
  const abs = ms(f.absolute_s)
  if (abs !== null) fields.absolute_ms = Math.max(0, abs)
  const dur = ms(f.duration_s)
  if (dur !== null && dur > 0) fields.duration_ms = dur
  const te = ms(f.trim_end_s)
  if (te !== null && te > 0) fields.trim_end_ms = te
  return {
    fields,
    clear: {
      clear_end_block: !f.end_block_sid,
      clear_duration: !(dur !== null && dur > 0),
      clear_trim_end: !(te !== null && te > 0),
    },
  }
}

function findGroup(plan: PlanDetail, sid: string | null): SceneGroup | null {
  if (!sid) return null
  for (const c of plan.scenes)
    for (const [i, sc] of c.scenes.entries())
      if (sc.blocks.some((b) => b.sid === sid))
        return { key: sc.key, chapterTitle: c.title, chapterSid: c.chapter_sid, label: sceneLabel(c.title, sc.scene_id, i), scene: sc, events: [] }
  return null
}

/** Ereignis anlegen oder bearbeiten – inklusive Vorschlägen, Suche, Vorhören und Zuweisen. */
export function EventEditor({
  projectId,
  plan,
  overview,
  event,
  createIn,
  onClose,
}: {
  projectId: string
  plan: PlanDetail
  overview: SoundOverview
  event?: SoundEvent
  createIn?: SceneGroup
  onClose: () => void
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const group = createIn ?? findGroup(plan, event?.block_sid ?? null)
  const [f, setF] = useState<FormState>(() => initial(event ?? null, group))
  const set = <K extends keyof FormState>(k: K, v: FormState[K]) => setF((p) => ({ ...p, [k]: v }))
  const allBlocks = plan.scenes.flatMap((c) =>
    c.scenes.flatMap((s, si) => s.blocks.map((b, bi) => ({ ...b, label: `${c.title} · ${s.scene_id || `#${si + 1}`} · B${bi + 1}` }))),
  )
  const [error, setError] = useState<unknown>(null)
  const queryError = f.query_en && !ASCII.test(f.query_en) ? 'Bitte englische Suchbegriffe ohne Umlaute und Sonderzeichen.' : null

  const save = useMutation({
    mutationFn: async () => {
      const { fields, clear } = formToFields(f)
      if (event) return soundApi.patchEvent(event.id, { ...fields, ...clear })
      const block = allBlocks.find((b) => b.sid === fields.block_sid)
      const chapter = plan.scenes.find((c) => c.scenes.some((s) => s.blocks.some((b) => b.sid === block?.sid)))
      const scene = chapter?.scenes.find((s) => s.blocks.some((b) => b.sid === block?.sid))
      return soundApi.createEvent(plan.id, { ...fields, chapter_sid: chapter?.chapter_sid, scene_id: scene?.scene_id })
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      toast.success(event ? 'Ereignis gespeichert – es ist jetzt vor Neuanalysen geschützt' : 'Ereignis angelegt')
      onClose()
    },
    onError: setError,
  })

  return (
    <Dialog
      open
      onOpenChange={(o) => (o ? null : onClose())}
      title={event ? 'Ereignis bearbeiten' : 'Ereignis hinzufügen'}
      description={group ? group.label : 'Block wählen, an dem das Geräusch verankert wird.'}
      size="xl"
      testId="event-editor"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Abbrechen
          </Button>
          <Button variant="primary" loading={save.isPending} disabled={!!queryError || (!f.description.trim() && !f.query_en.trim())} onClick={() => save.mutate()} data-testid="save-event">
            Speichern
          </Button>
        </>
      }
    >
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="space-y-4">
          {event?.stale ? (
            <Notice tone="warning" title="Veraltet">
              Der verankerte Block wurde im Skript geändert. Prüfe Beschreibung und Anker und speichere, um das Ereignis
              erneut zu bestätigen.
            </Notice>
          ) : null}
          {event?.text_ref ? (
            <p className="rounded-lg bg-surface-2 px-3 py-2 text-sm text-muted">
              <span className="font-medium text-fg">Bezug:</span> {event.text_ref}
            </p>
          ) : null}
          <Field label="Beschreibung">
            {({ id }) => <Input id={id} value={f.description} maxLength={500} onChange={(e) => set('description', e.target.value)} placeholder="z. B. schwere Holztür fällt ins Schloss" />}
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Suchbegriff (englisch)" error={queryError} help="Nur dieser Begriff wird bei Online-Suchen übertragen.">
              {({ id, describedBy }) => (
                <Input id={id} lang="en" aria-describedby={describedBy} value={f.query_en} maxLength={200} onChange={(e) => set('query_en', e.target.value)} placeholder="heavy wooden door slam" />
              )}
            </Field>
            <Field label="Alternativen (kommagetrennt)">
              {({ id }) => <Input id={id} lang="en" value={f.alt_queries} onChange={(e) => set('alt_queries', e.target.value)} placeholder="door slam, door close" />}
            </Field>
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Art">
              {({ id }) => (
                <Select id={id} value={f.event_type} onChange={(e) => set('event_type', e.target.value as EventType)}>
                  {Object.entries(EVENT_TYPE_LABEL).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Vorkommen">
              {({ id }) => (
                <Select id={id} value={f.occurrence} onChange={(e) => set('occurrence', e.target.value as Occurrence)}>
                  {Object.entries(OCCURRENCE_LABEL).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Priorität" help="Erforderliche Ereignisse blockieren die Freigabe, solange kein Geräusch gewählt ist.">
              {({ id, describedBy }) => (
                <Select id={id} aria-describedby={describedBy} value={f.priority} onChange={(e) => set('priority', e.target.value as Priority)}>
                  {Object.entries(PRIORITY_LABEL).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
          <fieldset className="space-y-3 rounded-xl border border-line p-3">
            <legend className="px-1 text-sm font-semibold">Zeitpunkt</legend>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Block">
                {({ id }) => (
                  <Select id={id} value={f.block_sid} onChange={(e) => set('block_sid', e.target.value)} data-testid="event-block">
                    {allBlocks.map((b) => (
                      <option key={b.sid} value={b.sid}>
                        {b.label} – {b.role}: {b.text.slice(0, 40)}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field label="Anker">
                {({ id }) => (
                  <Select id={id} value={f.anchor} onChange={(e) => set('anchor', e.target.value as Anchor)}>
                    {Object.entries(ANCHOR_LABEL).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              {f.anchor === 'absolute' ? (
                <Field label="Startzeit in der Szene (s)">
                  {({ id }) => <Input id={id} inputMode="decimal" value={f.absolute_s} onChange={(e) => set('absolute_s', e.target.value)} />}
                </Field>
              ) : (
                <Field label="Versatz (s)" help="Negativ = früher">
                  {({ id, describedBy }) => <Input id={id} inputMode="decimal" aria-describedby={describedBy} value={f.offset_s} onChange={(e) => set('offset_s', e.target.value)} />}
                </Field>
              )}
              {f.anchor === 'sentence_start' || f.anchor === 'sentence_end' ? (
                <Field label="Satz (ab 0)">
                  {({ id }) => <Input id={id} inputMode="numeric" value={f.sentence_index} onChange={(e) => set('sentence_index', e.target.value)} />}
                </Field>
              ) : null}
              <Field label="Bis Block (Atmosphäre)">
                {({ id }) => (
                  <Select id={id} value={f.end_block_sid} onChange={(e) => set('end_block_sid', e.target.value)}>
                    <option value="">– nur dieser Block –</option>
                    {allBlocks.map((b) => (
                      <option key={b.sid} value={b.sid}>
                        {b.label}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            </div>
          </fieldset>
          <fieldset className="space-y-3 rounded-xl border border-line p-3">
            <legend className="px-1 text-sm font-semibold">Klang</legend>
            <div>
              <span className="hw-label">Lautstärke</span>
              <Slider label="Lautstärke" value={f.gain_db} min={-40} max={6} step={0.5} onValueChange={(v) => set('gain_db', v)} format={formatDb} />
            </div>
            <div>
              <span className="hw-label">Panorama</span>
              <Slider label="Panorama" value={f.pan} min={-1} max={1} step={0.05} onValueChange={(v) => set('pan', v)} format={formatPan} />
            </div>
            <div className="grid gap-3 sm:grid-cols-4">
              <Field label="Dauer (s)" help="leer = Dateilänge">
                {({ id, describedBy }) => <Input id={id} inputMode="decimal" aria-describedby={describedBy} value={f.duration_s} onChange={(e) => set('duration_s', e.target.value)} />}
              </Field>
              <Field label="Einblenden (s)">
                {({ id }) => <Input id={id} inputMode="decimal" value={f.fade_in_s} onChange={(e) => set('fade_in_s', e.target.value)} />}
              </Field>
              <Field label="Ausblenden (s)">
                {({ id }) => <Input id={id} inputMode="decimal" value={f.fade_out_s} onChange={(e) => set('fade_out_s', e.target.value)} />}
              </Field>
              <Field label="Hall">
                {({ id }) => (
                  <Select id={id} value={f.reverb} onChange={(e) => set('reverb', e.target.value as Reverb)}>
                    {Object.entries(REVERB_LABEL).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field label="Schnitt Anfang (s)">
                {({ id }) => <Input id={id} inputMode="decimal" value={f.trim_start_s} onChange={(e) => set('trim_start_s', e.target.value)} />}
              </Field>
              <Field label="Schnitt Ende (s)" help="leer = Dateiende">
                {({ id, describedBy }) => <Input id={id} inputMode="decimal" aria-describedby={describedBy} value={f.trim_end_s} onChange={(e) => set('trim_end_s', e.target.value)} />}
              </Field>
            </div>
            <div className="flex flex-wrap gap-x-6 gap-y-2">
              <Checkbox checked={f.loop} onCheckedChange={(v) => set('loop', v)} label="Wiederholen (Loop)" />
              <Checkbox checked={f.duck} onCheckedChange={(v) => set('duck', v)} label="Unter Sprache absenken (Ducking)" />
              <Checkbox checked={f.muted} onCheckedChange={(v) => set('muted', v)} label="Stumm" />
            </div>
          </fieldset>
          {error ? <ErrorBox error={error} compact /> : null}
        </div>
        {event ? (
          <CandidatesPanel projectId={projectId} overview={overview} event={event} query={f.query_en} alternatives={f.alt_queries} />
        ) : (
          <Notice tone="info" title="Geräusch wählen">
            Nach dem Speichern kannst du über „Bearbeiten“ passende Geräusche suchen, vorhören und zuweisen.
          </Notice>
        )}
      </div>
    </Dialog>
  )
}

function CandidatesPanel({
  projectId,
  overview,
  event,
  query,
  alternatives,
}: {
  projectId: string
  overview: SoundOverview
  event: SoundEvent
  query: string
  alternatives: string
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const [online, setOnline] = useState(overview.online.allowed)
  const [result, setResult] = useState<SearchResult | null>(null)
  const [error, setError] = useState<unknown>(null)
  const candidates = result?.candidates ?? event.candidates
  const refresh = () => void qc.invalidateQueries({ queryKey: ['p', projectId] })

  const search = useMutation({
    mutationFn: () =>
      soundApi.search({
        project_id: projectId,
        query_en: query.trim(),
        alternatives: alternatives
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean)
          .slice(0, 6),
        event_type: event.event_type,
        duration_s: event.duration_ms ? event.duration_ms / 1000 : null,
        online: online && overview.online.allowed,
        event_id: event.id,
      }),
    onSuccess: (r) => {
      setResult(r)
      refresh()
    },
    onError: setError,
  })
  const assign = useMutation({
    mutationFn: (c: Candidate) =>
      c.library_id
        ? soundApi.assign(event.id, { asset_id: c.library_id })
        : soundApi.assign(event.id, { provider: c.provider, item_id: c.item_id }),
    onSuccess: (r) => {
      if (r.job) {
        upsertJob(qc, r.job)
        toast.success('Download gestartet – die Datei wird geprüft und dann zugewiesen')
      } else toast.success('Geräusch zugewiesen')
      refresh()
    },
    onError: setError,
  })
  const unassign = useMutation({ mutationFn: () => soundApi.unassign(event.id), onSuccess: refresh, onError: setError })

  return (
    <section className="space-y-3" aria-label="Geräusch wählen" data-testid="candidates-panel">
      <h3 className="font-semibold">Geräusch</h3>
      {event.asset ? (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-success/40 bg-success-soft px-3 py-2 text-sm" data-testid="assigned-asset">
          <PreviewButton url={soundApi.assetAudioUrl(event.asset.id)} label={event.asset.title} />
          <span className="min-w-0 flex-1 truncate font-medium">{event.asset.title}</span>
          <Badge tone={licenseTone(event.asset.license_code)}>{event.asset.license_label}</Badge>
          <Button size="sm" variant="ghost" icon={<Unlink className="size-3.5" aria-hidden />} onClick={() => unassign.mutate()} loading={unassign.isPending}>
            Lösen
          </Button>
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" icon={<Search className="size-3.5" aria-hidden />} onClick={() => search.mutate()} loading={search.isPending} disabled={query.trim().length < 2 || !ASCII.test(query)} data-testid="search-event">
          Suchen
        </Button>
        <Checkbox
          checked={online && overview.online.allowed}
          disabled={!overview.online.allowed}
          onCheckedChange={setOnline}
          label={
            <span className="inline-flex items-center gap-1">
              <Globe2 className="size-3.5" aria-hidden /> Online-Anbieter einbeziehen
            </span>
          }
        />
      </div>
      {!overview.online.allowed ? <p className="text-xs text-muted">Nur lokale Bibliothek: {overview.online.reason}</p> : null}
      {result ? (
        <p className="text-xs text-muted" data-testid="search-summary">
          {result.used_provider ? `Treffer über ${providerLabel(result.used_provider)}` : 'Keine passenden Treffer'}
          {result.fallback_reason ? ` – Ausweichen: ${result.fallback_reason}` : ''}
          {result.log.length ? ` · geprüft: ${result.log.map((l) => `${l.label ?? l.provider} (${l.status ?? '–'})`).join(', ')}` : ''}
        </p>
      ) : null}
      {candidates.length ? (
        <ul className="space-y-2" data-testid="candidates">
          {candidates.map((c) => (
            <li key={`${c.provider}:${c.item_id}`} className="rounded-xl border border-line bg-surface-2 p-3" data-testid="candidate" data-provider={c.provider}>
              <div className="flex items-start gap-2">
                <PreviewButton
                  url={c.library_id ? soundApi.assetAudioUrl(c.library_id) : soundApi.onlinePreviewUrl(c.provider, c.item_id, projectId)}
                  label={c.title}
                />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{c.title}</p>
                  <p className="text-xs text-muted">
                    {providerLabel(c.library_id ? 'local' : c.provider)}
                    {c.author ? ` · ${c.author}` : ''} · {c.duration_s ? `${c.duration_s.toFixed(1).replace('.', ',')} s` : 'Dauer unbekannt'}
                    {c.filesize ? ` · ${formatBytes(c.filesize)}` : ''} · Eignung {Math.round(c.score * 100)} %
                  </p>
                  <div className="mt-1 flex flex-wrap gap-1">
                    <Badge tone={c.license_ok ? licenseTone(c.license_code) : 'danger'} title={c.license_reason || undefined} wrap>
                      {c.license_label}
                      {c.license_ok ? '' : ` – ${c.license_reason}`}
                    </Badge>
                    {c.upstream_source ? <Badge>{c.upstream_source}</Badge> : null}
                  </div>
                  {c.reasons.length ? <p className="mt-1 text-xs text-subtle">{c.reasons.slice(0, 3).join(' · ')}</p> : null}
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  icon={c.library_id ? undefined : <Download className="size-3.5" aria-hidden />}
                  disabled={!c.license_ok}
                  loading={assign.isPending && assign.variables?.item_id === c.item_id}
                  onClick={() => assign.mutate(c)}
                  data-testid="assign-candidate"
                >
                  Übernehmen
                </Button>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted">Noch keine Vorschläge. Suchbegriff prüfen und „Suchen“ wählen.</p>
      )}
      {error ? <ErrorBox error={error} compact /> : null}
    </section>
  )
}
