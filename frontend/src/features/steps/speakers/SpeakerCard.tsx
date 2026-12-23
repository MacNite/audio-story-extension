import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, BadgeCheck, Combine, ListChecks, MoreHorizontal, Pencil, Play, Plus, Sparkles, Split, Wand2, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { isApiError } from '../../../api/client'
import { speakerApi, transcriptApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Role, Segment, Source, Speaker, SplitSuggestion } from '../../../api/types'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { Dialog } from '../../../components/ui/Dialog'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Checkbox, Field, Input, Select } from '../../../components/ui/Field'
import { Menu, MenuContent, MenuItem, MenuLabel, MenuSeparator, MenuTrigger } from '../../../components/ui/Menu'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useJob } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { formatClock, formatDuration, formatPrecise, parseClock, plural } from '../../../lib/format'
import { sourceTrack } from '../common'
import { ClipRow } from './ClipEditor'
import { rolesOf } from './speakerLogic'

function SpeakerName({ speaker, projectId }: { speaker: Speaker; projectId: string }) {
  const qc = useQueryClient()
  const save = useSave()
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState(speaker.name)
  const commit = async () => {
    setEditing(false)
    const v = value.trim()
    if (!v || v === speaker.name) {
      setValue(speaker.name)
      return
    }
    await save.run(`speaker-name:${speaker.id}`, async () => {
      await speakerApi.patch(speaker.id, { name: v })
      await qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
    })
  }
  if (editing) {
    return (
      <Input
        autoFocus
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onBlur={() => void commit()}
        onKeyDown={(e) => {
          if (e.key === 'Enter') void commit()
          if (e.key === 'Escape') {
            setValue(speaker.name)
            setEditing(false)
          }
        }}
        aria-label="Name des Sprechers"
        className="h-9 max-w-xs py-1 font-display text-lg"
      />
    )
  }
  return (
    <div className="flex min-w-0 items-center gap-1">
      <h3 className="truncate font-display text-lg font-semibold" data-testid="speaker-name">
        {speaker.name}
      </h3>
      <IconButton size="sm" label={`Sprecher „${speaker.name}“ umbenennen`} onClick={() => setEditing(true)}>
        <Pencil className="size-3.5" aria-hidden />
      </IconButton>
    </div>
  )
}

/** Abschnitte eines Sprechers: prüfen, neu zuordnen, abtrennen. */
export function SpeakerSegmentsDialog({
  projectId,
  speaker,
  speakers,
  roles,
  sources,
  suggest = false,
  open,
  onOpenChange,
}: {
  projectId: string
  speaker: Speaker
  speakers: Speaker[]
  roles: Role[]
  sources: Map<string, Source>
  /** Gleich beim Öffnen einen Vorschlag zum Aufteilen berechnen. */
  suggest?: boolean
  open: boolean
  onOpenChange: (o: boolean) => void
}) {
  const qc = useQueryClient()
  const player = usePlayer()
  const toast = useToast()
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [filter, setFilter] = useState<'alle' | 'unklar' | 'vorschlag'>('alle')
  const [target, setTarget] = useState('')
  const [role, setRole] = useState('')
  const [splitName, setSplitName] = useState('')
  const [jobId, setJobId] = useState<string | null>(null)
  const [applied, setApplied] = useState<string | null>(null)
  const proposalJob = useJob(jobId)
  const proposal = proposalJob.data?.status === 'succeeded' ? (proposalJob.data.result as unknown as SplitSuggestion) : null
  const analyse = useMutation({
    mutationFn: () => speakerApi.suggestSplit(speaker.id),
    onSuccess: (job) => {
      upsertJob(qc, job)
      setJobId(job.id)
    },
  })
  const { mutate: startAnalysis } = analyse
  useEffect(() => {
    if (open && suggest) startAnalysis()
  }, [open, suggest, startAnalysis])
  // Vorschlag nur vormarkieren – abgetrennt wird erst auf Knopfdruck
  if (proposal && jobId && applied !== jobId) {
    setApplied(jobId)
    if (proposal.level !== 'unlikely') {
      setSelected(new Set(proposal.segment_ids))
      setFilter('vorschlag')
    }
  }
  const analysing = analyse.isPending || (!!jobId && (!proposalJob.data || isActive(proposalJob.data)))
  const unsure = useMemo(() => new Set(proposal?.uncertain_ids ?? []), [proposal])
  const second = useMemo(() => new Set(proposal?.segment_ids ?? []), [proposal])
  const q = useQuery({
    queryKey: qk.speakerSegments(projectId, speaker.id),
    queryFn: () => speakerApi.segments(speaker.id, 2000),
    enabled: open,
  })
  const segs = useMemo(
    () =>
      (q.data ?? []).filter((s) =>
        filter === 'alle' ? true : filter === 'vorschlag' ? second.has(s.id) || unsure.has(s.id) : s.speaker_ambiguous || s.speaker_overlap,
      ),
    [q.data, filter, second, unsure],
  )
  const ids = [...selected]
  const done = (msg: string) => {
    toast.success(msg, 'Mit „Rückgängig“ zurücknehmbar.')
    setSelected(new Set())
    setJobId(null)
    setFilter('alle')
    void qc.invalidateQueries({ queryKey: ['p', projectId] })
  }
  const reassign = useMutation({
    mutationFn: () => transcriptApi.bulkAssign({ segment_ids: ids, speaker_id: target }),
    onSuccess: (r) => done(`${plural(r.updated, 'Abschnitt', 'Abschnitte')} neu zugeordnet`),
  })
  const assignRole = useMutation({
    mutationFn: () => transcriptApi.bulkAssign({ segment_ids: ids, role_id: role === '-' ? '' : role }),
    onSuccess: (r) => done(`Rolle für ${plural(r.updated, 'Abschnitt', 'Abschnitte')} gesetzt`),
  })
  const split = useMutation({
    mutationFn: () => speakerApi.split(speaker.id, ids, splitName.trim() || undefined),
    onSuccess: (r) => {
      setSplitName('')
      done(`Neuer Sprecher „${r.name}“ abgetrennt`)
    },
  })
  const err = reassign.error ?? assignRole.error ?? split.error
  const toggle = (id: string, on: boolean) =>
    setSelected((prev) => {
      const n = new Set(prev)
      if (on) n.add(id)
      else n.delete(id)
      return n
    })
  const roleName = (id: string | null) => roles.find((r) => r.id === id)?.name
  const others = speakers.filter((s) => s.id !== speaker.id)

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Abschnitte von ${speaker.name}`}
      description="Markiere Abschnitte, um sie einem anderen Sprecher oder einer Rolle zuzuordnen oder als neuen Sprecher abzutrennen."
      size="xl"
      testId="speaker-segments-dialog"
    >
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <Select value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)} className="w-auto py-1.5" aria-label="Filter">
            <option value="alle">Alle Abschnitte</option>
            <option value="unklar">Nur unklare / Überlappungen</option>
            {proposal ? <option value="vorschlag">Vorschlag: zweite Stimme</option> : null}
          </Select>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set(segs.map((s) => s.id)))} disabled={!segs.length}>
            Alle markieren
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())} disabled={!selected.size}>
            Markierung aufheben
          </Button>
          <span className="text-sm text-muted">{selected.size} markiert</span>
          <div className="flex-1" />
          <Button size="sm" variant="secondary" icon={<Wand2 className="size-3.5" aria-hidden />} loading={analysing} onClick={() => startAnalysis()} data-testid="suggest-split">
            Zwei Stimmen trennen lassen
          </Button>
        </div>
        {analysing ? <p className="text-sm text-muted">Die Passagen werden verglichen. Es wird noch nichts geändert.</p> : null}
        {proposal ? (
          <p className="rounded-lg border border-line bg-surface-2 px-3 py-2 text-sm" data-testid="split-proposal">
            {proposal.level === 'unlikely'
              ? 'Die Passagen klingen einheitlich – vermutlich ist es nur eine Person. Du kannst trotzdem von Hand aufteilen.'
              : `${proposal.level === 'clear' ? 'Zwei klar verschiedene Stimmen gefunden.' : 'Möglicherweise zwei Stimmen, aber nicht eindeutig.'} Die zweite ist markiert: Höre hinein, passe die Markierung an und wähle „Abtrennen“.`}
          </p>
        ) : null}
        {analyse.error ? <ErrorBox error={analyse.error} compact /> : null}
        {proposalJob.data?.status === 'failed' ? (
          <ErrorBox error={new Error(proposalJob.data.error ?? 'Der Vorschlag konnte nicht berechnet werden.')} compact />
        ) : null}

        <div className="sticky top-0 z-10 grid gap-2 rounded-xl border border-line bg-surface-2 p-3 md:grid-cols-3">
          <div className="flex items-end gap-2">
            <Field label="Anderem Sprecher zuordnen" className="flex-1">
              {({ id }) => (
                <Select id={id} value={target} onChange={(e) => setTarget(e.target.value)}>
                  <option value="">Sprecher wählen …</option>
                  {others.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.source_name})
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Button size="md" disabled={!selected.size || !target} loading={reassign.isPending} onClick={() => reassign.mutate()}>
              Zuordnen
            </Button>
          </div>
          <div className="flex items-end gap-2">
            <Field label="Rolle setzen" className="flex-1">
              {({ id }) => (
                <Select id={id} value={role} onChange={(e) => setRole(e.target.value)}>
                  <option value="">Rolle wählen …</option>
                  <option value="-">Keine Rolle (zurücksetzen)</option>
                  {roles.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Button size="md" disabled={!selected.size || !role} loading={assignRole.isPending} onClick={() => assignRole.mutate()}>
              Setzen
            </Button>
          </div>
          <div className="flex items-end gap-2">
            <Field label="Als neuen Sprecher abtrennen" className="flex-1">
              {({ id }) => <Input id={id} value={splitName} placeholder="Name (optional)" onChange={(e) => setSplitName(e.target.value)} />}
            </Field>
            <Button
              size="md"
              icon={<Split className="size-4" aria-hidden />}
              disabled={!selected.size || selected.size === (q.data?.length ?? 0)}
              loading={split.isPending}
              onClick={() => split.mutate()}
            >
              Abtrennen
            </Button>
          </div>
        </div>
        {err ? <ErrorBox error={err} compact /> : null}

        {q.isPending ? <Spinner label="Abschnitte werden geladen …" /> : null}
        {q.error ? <ErrorBox error={q.error} onRetry={() => void q.refetch()} /> : null}
        <ul className="divide-y divide-line rounded-xl border border-line">
          {segs.map((s: Segment) => (
            <li key={s.id} className="flex items-start gap-3 px-3 py-2" data-testid="speaker-segment">
              <Checkbox
                checked={selected.has(s.id)}
                onCheckedChange={(v) => toggle(s.id, v)}
                label={<span className="sr-only">Abschnitt ab {formatClock(s.start)} markieren</span>}
              />
              <IconButton
                size="sm"
                label={`Ab ${formatClock(s.start)} anhören`}
                onClick={() => {
                  const src = sources.get(s.source_id)
                  if (src) player.playAt(sourceTrack(src), s.start, s.end)
                }}
              >
                <Play className="size-3.5" aria-hidden />
              </IconButton>
              <div className="min-w-0 flex-1 text-sm">
                <p className="font-mono text-xs text-muted">
                  {formatPrecise(s.start)} – {formatPrecise(s.end)}
                  {sources.size > 1 ? <span className="ml-2 font-sans">{sources.get(s.source_id)?.display_name}</span> : null}
                  {roleName(s.role_id) ? <span className="ml-2 font-sans">Rolle: {roleName(s.role_id)}</span> : null}
                </p>
                <p>{s.text}</p>
              </div>
              <div className="flex flex-col items-end gap-1">
                {unsure.has(s.id) ? <Badge tone="warning">Grenzfall</Badge> : null}
                {s.speaker_ambiguous ? <Badge tone="warning">Unklar</Badge> : null}
                {s.speaker_overlap ? <Badge tone="warning">Überlappung</Badge> : null}
                {s.speaker_manual ? <Badge tone="info">Manuell</Badge> : null}
              </div>
            </li>
          ))}
          {q.data && !segs.length ? <li className="px-3 py-4 text-sm text-muted">Keine passenden Abschnitte.</li> : null}
        </ul>
      </div>
    </Dialog>
  )
}

function AddClipDialog({
  projectId,
  speaker,
  sources,
  open,
  onOpenChange,
}: {
  projectId: string
  speaker: Speaker
  sources: Map<string, Source>
  open: boolean
  onOpenChange: (o: boolean) => void
}) {
  const qc = useQueryClient()
  const player = usePlayer()
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const own = speaker.sources.map((x) => sources.get(x.id)).filter((x): x is Source => !!x)
  const [pickedSource, setPickedSource] = useState<string | null>(null)
  const sourceId = pickedSource ?? (own.some((x) => x.id === speaker.source_id) ? speaker.source_id : (own[0]?.id ?? speaker.source_id))
  const segs = useQuery({
    queryKey: qk.speakerSegments(projectId, speaker.id),
    queryFn: () => speakerApi.segments(speaker.id, 2000),
    enabled: open,
  })
  const add = useMutation({
    mutationFn: (body: { source_id: string; start: number; end: number; ref_text?: string }) => speakerApi.addClip(speaker.id, body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
      onOpenChange(false)
    },
  })
  const s = parseClock(start)
  const e = parseClock(end)
  const rangeError = start && end && (s == null || e == null || e - s < 0.5) ? 'Bitte gültige Zeiten eingeben (Ende nach Anfang).' : null
  const candidates = (segs.data ?? []).filter((x) => !x.speaker_overlap && x.end - x.start >= 2).slice(0, 80)
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Hörprobe für ${speaker.name} hinzufügen`}
      description="Wähle einen Abschnitt aus dem Transkript oder gib einen Zeitbereich in der Quelle an."
      size="lg"
      testId="add-clip-dialog"
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          {own.length > 1 ? (
            <Field label="Folge">
              {({ id }) => (
                <Select id={id} value={sourceId} onChange={(e) => setPickedSource(e.target.value)} className="max-w-56">
                  {own.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.display_name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
          <Field label="Anfang (m:ss,z)">{({ id }) => <Input id={id} value={start} onChange={(ev) => setStart(ev.target.value)} className="w-32 font-mono" placeholder="0:12,5" />}</Field>
          <Field label="Ende">{({ id }) => <Input id={id} value={end} onChange={(ev) => setEnd(ev.target.value)} className="w-32 font-mono" placeholder="0:20,0" />}</Field>
          <Button
            variant="primary"
            disabled={s == null || e == null || e - s < 0.5}
            loading={add.isPending && add.variables?.ref_text === undefined}
            onClick={() => s != null && e != null && add.mutate({ source_id: sourceId, start: s, end: e })}
          >
            Bereich übernehmen
          </Button>
        </div>
        {rangeError ? <p className="text-xs text-danger">{rangeError}</p> : null}
        {add.error ? <ErrorBox error={add.error} compact /> : null}
        <div>
          <h4 className="hw-eyebrow mb-2">Aus Abschnitten dieses Sprechers</h4>
          {segs.isPending ? <Spinner /> : null}
          <ul className="hw-scroll max-h-80 divide-y divide-line overflow-y-auto rounded-xl border border-line">
            {candidates.map((x) => (
              <li key={x.id} className="flex items-start gap-2 px-3 py-2 text-sm">
                <IconButton size="sm" label={`Ab ${formatClock(x.start)} anhören`} onClick={() => {
                    const src = sources.get(x.source_id)
                    if (src) player.playAt(sourceTrack(src), x.start, x.end)
                  }}>
                  <Play className="size-3.5" aria-hidden />
                </IconButton>
                <div className="min-w-0 flex-1">
                  <p className="font-mono text-xs text-muted">
                    {formatPrecise(x.start)} – {formatPrecise(x.end)}
                    {own.length > 1 ? <span className="ml-2 font-sans">{sources.get(x.source_id)?.display_name}</span> : null}
                  </p>
                  <p className="line-clamp-2">{x.text}</p>
                </div>
                <Button size="sm" onClick={() => add.mutate({ source_id: x.source_id, start: x.start, end: x.end, ref_text: x.text })} loading={add.isPending && add.variables?.start === x.start}>
                  Übernehmen
                </Button>
              </li>
            ))}
            {segs.data && !candidates.length ? <li className="px-3 py-3 text-muted">Keine geeigneten Abschnitte (mind. 2 s, ohne Überlappung).</li> : null}
          </ul>
        </div>
      </div>
    </Dialog>
  )
}

export function SpeakerCard({
  projectId,
  speaker,
  speakers,
  roles,
  sources,
  onCompare,
}: {
  projectId: string
  speaker: Speaker
  speakers: Speaker[]
  roles: Role[]
  sources: Map<string, Source>
  onCompare: (a: string, b: string) => void
}) {
  const qc = useQueryClient()
  const toast = useToast()
  const save = useSave()
  const [segmentsOpen, setSegmentsOpen] = useState(false)
  const [addOpen, setAddOpen] = useState(false)
  const linked = rolesOf(roles, speaker.id)
  const others = speakers.filter((s) => s.id !== speaker.id)
  const suggest = useMutation({
    mutationFn: () => speakerApi.suggestClips(speaker.id),
    onSuccess: (clips) => {
      toast.success('Hörproben neu vorgeschlagen', plural(clips.length, 'Hörprobe', 'Hörproben'))
      void qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
    },
    onError: (e) => toast.error(isApiError(e) ? e.message : 'Vorschlag fehlgeschlagen', isApiError(e) ? e.hint : null),
  })
  // Sprecher und Rollen sind unabhängig: eine Verknüpfung ändert nie die übrigen
  const setRole = (r: Role, on: boolean) =>
    save.run(`speaker-role:${speaker.id}:${r.id}`, async () => {
      await speakerApi.patchRole(r.id, { speaker_ids: on ? [...r.speaker_ids, speaker.id] : r.speaker_ids.filter((x) => x !== speaker.id) })
      await qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
    })
  const verify = useMutation({
    mutationFn: () => speakerApi.patch(speaker.id, { verified: !speaker.verified }),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.speakers(projectId) }),
    onError: (e) => toast.error(isApiError(e) ? e.message : 'Nicht gespeichert', isApiError(e) ? e.hint : null),
  })
  const setColor = async (color: string) => {
    await save.run(`speaker-color:${speaker.id}`, async () => {
      await speakerApi.patch(speaker.id, { color })
      await qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
    })
  }

  return (
    <article
      className="hw-card overflow-hidden"
      style={{ borderTopColor: speaker.color, borderTopWidth: 4 }}
      data-testid="speaker-card"
      data-speaker-id={speaker.id}
      aria-label={`Sprecher ${speaker.name}`}
    >
      <div className="space-y-4 p-4">
        <div className="flex items-start gap-3">
          <label className="relative mt-1 size-6 shrink-0 cursor-pointer overflow-hidden rounded-full ring-2 ring-line" style={{ backgroundColor: speaker.color }} title="Farbe ändern">
            <span className="sr-only">Farbe von {speaker.name}</span>
            <input type="color" value={speaker.color} onChange={(e) => void setColor(e.target.value)} className="absolute inset-0 cursor-pointer opacity-0" />
          </label>
          <div className="min-w-0 flex-1">
            <SpeakerName speaker={speaker} projectId={projectId} />
            <p className="text-xs text-muted">
              {speaker.sources.length > 1 ? `In ${plural(speaker.sources.length, 'Folge', 'Folgen')}` : `${speaker.label} · ${speaker.source_name}`}
              {speaker.aliases.length ? ` · auch: ${speaker.aliases.join(', ')}` : ''}
            </p>
          </div>
          <Button
            size="sm"
            variant={speaker.verified ? 'secondary' : 'ghost'}
            aria-pressed={speaker.verified}
            icon={<BadgeCheck className="size-3.5" aria-hidden />}
            loading={verify.isPending}
            onClick={() => verify.mutate()}
            title="Geprüfte Sprecher behalten ihre Zuordnung bei jeder neuen Analyse."
            data-testid="speaker-verify"
          >
            {speaker.verified ? 'Geprüft' : 'Prüfen'}
          </Button>
          <Menu>
            <MenuTrigger asChild>
              <IconButton size="sm" label={`Aktionen für ${speaker.name}`}>
                <MoreHorizontal className="size-4" aria-hidden />
              </IconButton>
            </MenuTrigger>
            <MenuContent>
              <MenuItem icon={<ListChecks className="size-4" aria-hidden />} onSelect={() => setSegmentsOpen(true)}>
                Abschnitte prüfen & zuordnen
              </MenuItem>
              <MenuItem icon={<Plus className="size-4" aria-hidden />} onSelect={() => setAddOpen(true)}>
                Hörprobe hinzufügen
              </MenuItem>
              <MenuItem icon={<Wand2 className="size-4" aria-hidden />} onSelect={() => suggest.mutate()}>
                Hörproben neu vorschlagen
              </MenuItem>
              {others.length ? (
                <>
                  <MenuSeparator />
                  <MenuLabel>Vergleichen & zusammenführen mit …</MenuLabel>
                  {others.map((o) => (
                    <MenuItem key={o.id} icon={<Combine className="size-4" aria-hidden />} onSelect={() => onCompare(speaker.id, o.id)}>
                      {o.name} ({o.source_name})
                    </MenuItem>
                  ))}
                </>
              ) : null}
            </MenuContent>
          </Menu>
        </div>

        <dl className="grid grid-cols-3 gap-2 text-sm">
          <div>
            <dt className="text-xs text-subtle">Sprechzeit</dt>
            <dd className="font-medium">{formatDuration(speaker.speech_seconds)}</dd>
          </div>
          <div>
            <dt className="text-xs text-subtle">Abschnitte</dt>
            <dd className="font-medium">{speaker.segments}</dd>
          </div>
          <div>
            <dt className="text-xs text-subtle">Hörproben</dt>
            <dd className="font-medium">{speaker.clips.length}</dd>
          </div>
        </dl>
        {speaker.ambiguous || speaker.overlap ? (
          <button
            type="button"
            onClick={() => setSegmentsOpen(true)}
            className="flex w-full items-center gap-2 rounded-lg border border-warning/40 bg-warning-soft px-3 py-2 text-left text-sm"
          >
            <AlertTriangle className="size-4 shrink-0 text-warning" aria-hidden />
            <span className="flex-1">
              {speaker.ambiguous ? `${speaker.ambiguous} unklar zugeordnet` : ''}
              {speaker.ambiguous && speaker.overlap ? ' · ' : ''}
              {speaker.overlap ? `${speaker.overlap} mit Überlappung` : ''}
            </span>
            <span className="text-xs font-semibold text-warning">Prüfen</span>
          </button>
        ) : null}
        {speaker.clips.length < 3 ? (
          <p className="flex items-center gap-2 text-xs text-warning">
            <AlertTriangle className="size-3.5" aria-hidden /> Weniger als 3 Hörproben – für eine Referenzstimme sind 3–5 gute Proben ideal.
          </p>
        ) : null}

        <div className="space-y-2">
          <Field label="Rollen / Figuren">
            {({ id }) => (
              <Select
                id={id}
                value=""
                onChange={(e) => {
                  const r = roles.find((x) => x.id === e.target.value)
                  if (r) void setRole(r, true)
                }}
                data-testid="speaker-role-select"
              >
                <option value="">{linked.length ? 'Weitere Rolle hinzufügen …' : 'Keine Rolle – Rolle hinzufügen …'}</option>
                {roles
                  .filter((r) => !linked.includes(r))
                  .map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                      {!r.confirmed ? ' (Vorschlag)' : ''}
                    </option>
                  ))}
              </Select>
            )}
          </Field>
          {linked.length ? (
            <ul className="flex flex-wrap gap-1.5" data-testid="speaker-roles">
              {linked.map((r) => (
                <li key={r.id} className="inline-flex items-center gap-1 rounded-full border border-line bg-surface-2 py-0.5 pr-0.5 pl-2.5 text-sm">
                  {r.name}
                  {!r.confirmed ? <span className="text-xs text-subtle">(Vorschlag)</span> : null}
                  <button
                    type="button"
                    className="inline-flex size-6 items-center justify-center rounded-full text-muted hover:bg-surface-3 hover:text-fg"
                    aria-label={`Rolle „${r.name}“ von ${speaker.name} lösen`}
                    onClick={() => void setRole(r, false)}
                  >
                    <X className="size-3.5" aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
          {linked.length > 1 ? (
            <p className="text-xs text-muted">
              Mehrere Rollen: Ohne Rolle am einzelnen Abschnitt gilt im Skript die zuerst angelegte. Setze die übrigen unter „Abschnitte prüfen &
              zuordnen“.
            </p>
          ) : null}
        </div>

        <div>
          <div className="mb-2 flex items-center justify-between">
            <h4 className="hw-eyebrow">Hörproben</h4>
            <div className="flex gap-1">
              <Button size="sm" variant="ghost" icon={<Sparkles className="size-3.5" aria-hidden />} loading={suggest.isPending} onClick={() => suggest.mutate()}>
                Neu vorschlagen
              </Button>
              <Button size="sm" variant="ghost" icon={<Plus className="size-3.5" aria-hidden />} onClick={() => setAddOpen(true)}>
                Hinzufügen
              </Button>
            </div>
          </div>
          {speaker.clips.length ? (
            <ul className="space-y-2">
              {speaker.clips.map((c) => (
                <ClipRow key={c.id} projectId={projectId} clip={c} speaker={speaker} source={sources.get(c.source_id)} />
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted">Noch keine Hörproben.</p>
          )}
        </div>
        <Button size="sm" variant="secondary" className="w-full" icon={<ListChecks className="size-4" aria-hidden />} onClick={() => setSegmentsOpen(true)}>
          Abschnitte prüfen & zuordnen
        </Button>
      </div>

      <SpeakerSegmentsDialog
        projectId={projectId}
        speaker={speaker}
        speakers={speakers}
        roles={roles}
        sources={sources}
        open={segmentsOpen}
        onOpenChange={setSegmentsOpen}
      />
      <AddClipDialog projectId={projectId} speaker={speaker} sources={sources} open={addOpen} onOpenChange={setAddOpen} />
    </article>
  )
}
