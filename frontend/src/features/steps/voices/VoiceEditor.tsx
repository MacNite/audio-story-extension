import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Copy, FlaskConical, Pause, Play, Sparkles, Star, Wand2 } from 'lucide-react'
import { useMemo, useState, type ReactNode } from 'react'
import { media, voiceApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Clip, ParamSpec, Speaker, TtsEngine, Voice, VoiceVersion } from '../../../api/types'
import { InlineJob } from '../../../components/jobs/JobCard'
import { usePlayer, type Track } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Field, Select, Slider, Textarea } from '../../../components/ui/Field'
import { useToast } from '../../../components/ui/Toast'
import { isActive, upsertJob, useJob, useJobsOfKind } from '../../../hooks/useJobs'
import { useSave } from '../../../hooks/useSave'
import { useSynced } from '../../../hooks/useSynced'
import { cn } from '../../../lib/cn'
import { formatDateTime, formatNumber, formatPrecise } from '../../../lib/format'
import { clipTrack } from '../common'

export const DEFAULT_TEST_SENTENCE = 'Der Wind trug den Geruch von Salz über die Klippen, und irgendwo schlug eine Tür.'

function PlayButton({ track, label, testId }: { track: Track; label: string; testId?: string }) {
  const player = usePlayer()
  const on = player.isCurrent(track.id) && player.playing
  return (
    <Button
      size="sm"
      variant="secondary"
      icon={on ? <Pause className="size-3.5" aria-hidden /> : <Play className="size-3.5" aria-hidden />}
      onClick={() => (on ? player.pause() : player.load(track, { autoplay: true }))}
      data-testid={testId}
    >
      {label}
    </Button>
  )
}

// ---------------------------------------------------------------------------- Parameter
function ParamsEditor({
  version,
  engine,
  disabled,
  onCommit,
}: {
  version: VoiceVersion
  engine: TtsEngine | undefined
  disabled: boolean
  onCommit: (params: Record<string, number>) => void
}) {
  const [values, setValues] = useSynced<Record<string, number>>(version.params, JSON.stringify(version.params))
  if (!engine) {
    return (
      <p className="text-xs text-muted">
        Die Engine „{version.engine}“ meldet derzeit keine einstellbaren Parameter (nicht verfügbar oder kein Worker online).
      </p>
    )
  }
  if (!engine.params.length) return <p className="text-xs text-muted">{engine.label} hat keine einstellbaren Parameter.</p>
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {engine.params.map((p: ParamSpec) => {
        const v = values[p.key] ?? p.default
        return (
          <div key={p.key}>
            <div className="flex items-baseline justify-between gap-2">
              <span className="hw-label mb-0">{p.label}</span>
              {p.post ? <span className="text-[0.68rem] text-subtle">Nachbearbeitung</span> : null}
            </div>
            <Slider
              value={v}
              min={p.min}
              max={p.max}
              step={p.step}
              label={p.label}
              disabled={disabled}
              format={(x) => formatNumber(x, p.step < 1 ? 2 : 0)}
              onValueChange={(x) => setValues((prev) => ({ ...prev, [p.key]: x }))}
              onValueCommit={(x) => onCommit({ ...values, [p.key]: x })}
            />
            {p.help ? <p className="mt-0.5 text-xs text-subtle">{p.help}</p> : null}
          </div>
        )
      })}
    </div>
  )
}

// ---------------------------------------------------------------------------- Testsatz + Vergleich
function TestPanel({
  projectId,
  voice,
  version,
  originalClip,
}: {
  projectId: string
  voice: Voice
  version: VoiceVersion
  originalClip: { clip: Clip; speaker: Speaker } | null
}) {
  const qc = useQueryClient()
  const [text, setText] = useState(DEFAULT_TEST_SENTENCE)
  const tests = useJobsOfKind(projectId, 'voice_test', (j) => j.params.version_id === version.id)
  const [jobId, setJobId] = useState<string | null>(null)
  const tracked = useJob(jobId ?? tests.latest?.id ?? null)
  const job = tracked.data ?? tests.latest
  const run = useMutation({
    mutationFn: () => voiceApi.test(version.id, text.trim()),
    onSuccess: (j) => {
      upsertJob(qc, j)
      setJobId(j.id)
    },
  })
  const blocked = voice.locked
  const resultTrack: Track | null =
    job && job.status === 'succeeded'
      ? { id: `test:${job.id}`, url: media.jobResult(job.id), title: `Testsatz – ${voice.name}`, subtitle: `Version ${version.version}` }
      : null
  return (
    <div className="space-y-3 rounded-xl border border-line bg-surface-2 p-3" data-testid="voice-test-panel">
      <Field label="Eigener Testsatz">
        {({ id }) => (
          <Textarea id={id} value={text} onChange={(e) => setText(e.target.value)} rows={2} className="min-h-[3rem]" maxLength={500} />
        )}
      </Field>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="primary"
          icon={<FlaskConical className="size-3.5" aria-hidden />}
          disabled={blocked || text.trim().length < 2 || isActive(job)}
          loading={run.isPending}
          onClick={() => run.mutate()}
        >
          Testsatz erzeugen
        </Button>
        {blocked ? <span className="text-xs text-danger">Gesperrt – keine Synthese möglich.</span> : null}
      </div>
      {run.error ? <ErrorBox error={run.error} compact /> : null}
      {job && isActive(job) ? <InlineJob job={job} /> : null}
      {job?.status === 'failed' ? <ErrorBox message={job.error ?? 'Synthese fehlgeschlagen.'} hint={job.error_hint} compact /> : null}
      {(resultTrack || originalClip) ? (
        <div className="grid gap-2 sm:grid-cols-2" aria-label="Vergleich Original und Synthese">
          <div className="rounded-lg border border-line bg-surface-1 p-3">
            <p className="hw-eyebrow mb-2">Original</p>
            {originalClip ? (
              <>
                <PlayButton track={clipTrack(originalClip.clip, originalClip.speaker)} label="Original anhören" />
                <p className="mt-2 line-clamp-3 text-xs text-muted">„{originalClip.clip.ref_text}“</p>
              </>
            ) : version.has_ref_audio ? (
              <PlayButton
                track={{ id: `ref:${version.id}`, url: media.versionReference(version.id), title: `Referenz – ${voice.name}` }}
                label="Referenz anhören"
              />
            ) : (
              <p className="text-xs text-muted">Keine Originalaufnahme (Standardstimme).</p>
            )}
          </div>
          <div className="rounded-lg border border-line bg-surface-1 p-3">
            <p className="hw-eyebrow mb-2">Synthese</p>
            {resultTrack ? (
              <>
                <PlayButton track={resultTrack} label="Synthese anhören" testId="play-test-result" />
                <p className="mt-2 line-clamp-3 text-xs text-muted">„{String(job?.params.text ?? '')}“</p>
              </>
            ) : (
              <p className="text-xs text-muted">Erzeuge einen Testsatz.</p>
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}

// ---------------------------------------------------------------------------- Versionen
function VersionRow({
  projectId,
  voice,
  version,
  engine,
  isCurrent,
  expanded,
  onToggle,
  originalClip,
}: {
  projectId: string
  voice: Voice
  version: VoiceVersion
  engine: TtsEngine | undefined
  isCurrent: boolean
  expanded: boolean
  onToggle: () => void
  originalClip: { clip: Clip; speaker: Speaker } | null
}) {
  const qc = useQueryClient()
  const save = useSave()
  const toast = useToast()
  const confirmed = !!version.confirmed_at
  const [refText, setRefText] = useSynced(version.ref_text ?? '')
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: qk.voices(projectId) })
    void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
  }
  const confirm = useMutation({
    mutationFn: () => voiceApi.confirmVersion(version.id),
    onSuccess: () => {
      toast.success(`Version ${version.version} bestätigt`)
      invalidate()
    },
  })
  const derive = useMutation({
    mutationFn: (params: Record<string, number>) => voiceApi.createVersion(voice.id, { from_version_id: version.id, params }),
    onSuccess: () => {
      toast.info('Neue Version angelegt', 'Bestätigte Versionen bleiben unverändert.')
      invalidate()
    },
  })
  const patch = (body: { params?: Record<string, number>; ref_text?: string }) =>
    void save.run(`version:${version.id}`, async () => {
      await voiceApi.patchVersion(version.id, body)
      invalidate()
    })
  const origin = version.origin as Record<string, unknown>
  const originText =
    origin.type === 'design'
      ? `Stimmdesign: „${String(origin.instruct ?? '')}“`
      : origin.type === 'reference'
        ? `Referenz-Hörprobe ${formatPrecise(Number(origin.start ?? 0))} – ${formatPrecise(Number(origin.end ?? 0))}`
        : origin.type === 'standard'
          ? `Standardstimme ${String(origin.voice ?? version.standard_voice ?? '')}`
          : origin.derived_from
            ? `Abgeleitet von früherer Version${origin.reason ? ` (${String(origin.reason)})` : ''}`
            : ''
  return (
    <li className={cn('rounded-xl border', isCurrent ? 'border-accent/50 bg-accent-soft/30' : 'border-line bg-surface-1')} data-testid="voice-version">
      <button type="button" className="flex w-full flex-wrap items-center gap-2 px-3 py-2.5 text-left" onClick={onToggle} aria-expanded={expanded}>
        <span className="font-semibold">Version {version.version}</span>
        {isCurrent ? <Badge tone="accent" icon={<Star className="size-3" aria-hidden />}>Aktiv</Badge> : null}
        {confirmed ? <Badge tone="success">Bestätigt</Badge> : <Badge tone="warning">Entwurf</Badge>}
        <span className="text-xs text-muted">
          {version.engine} · {version.model_id}
          {version.model_revision ? ` @ ${version.model_revision.slice(0, 10)}` : ''}
        </span>
        <span className="ml-auto text-xs text-subtle">{formatDateTime(version.created_at)}</span>
      </button>
      {expanded ? (
        <div className="space-y-3 border-t border-line px-3 py-3">
          {originText ? <p className="text-xs text-muted">Herkunft: {originText}</p> : null}
          {version.has_ref_audio || version.ref_text ? (
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span className="hw-label mb-0">Exakter Referenztext</span>
                {version.has_ref_audio ? (
                  <PlayButton
                    track={{ id: `ref:${version.id}`, url: media.versionReference(version.id), title: `Referenz – ${voice.name}`, subtitle: `Version ${version.version}` }}
                    label="Referenzaudio"
                  />
                ) : (
                  <Badge tone="danger">Referenzaudio gelöscht</Badge>
                )}
              </div>
              <Textarea
                value={refText}
                onChange={(e) => setRefText(e.target.value)}
                onBlur={() => refText.trim() !== (version.ref_text ?? '').trim() && patch({ ref_text: refText })}
                readOnly={confirmed}
                rows={2}
                className="min-h-[3rem] text-sm"
                aria-label={`Referenztext Version ${version.version}`}
              />
              <p className="text-xs text-subtle">Muss exakt dem Gesprochenen im Referenzaudio entsprechen.</p>
            </div>
          ) : null}
          <div>
            <p className="hw-label">Parameter{engine ? ` – ${engine.label}` : ''}</p>
            <ParamsEditor
              version={version}
              engine={engine}
              disabled={voice.locked}
              onCommit={(params) => (confirmed ? derive.mutate(params) : patch({ params }))}
            />
            {confirmed ? <p className="mt-1 text-xs text-subtle">Änderungen an einer bestätigten Version erzeugen automatisch eine neue Version.</p> : null}
          </div>
          {derive.error ? <ErrorBox error={derive.error} compact /> : null}
          <TestPanel projectId={projectId} voice={voice} version={version} originalClip={originalClip} />
          <div className="flex flex-wrap gap-2">
            {!confirmed ? (
              <Button
                size="sm"
                variant="primary"
                icon={<CheckCircle2 className="size-3.5" aria-hidden />}
                loading={confirm.isPending}
                disabled={voice.locked}
                onClick={() => confirm.mutate()}
              >
                Version {version.version} bestätigen
              </Button>
            ) : !isCurrent ? (
              <Button size="sm" variant="secondary" loading={confirm.isPending} disabled={voice.locked} onClick={() => confirm.mutate()}>
                Wieder aktivieren
              </Button>
            ) : null}
            <Button size="sm" variant="ghost" icon={<Copy className="size-3.5" aria-hidden />} loading={derive.isPending} disabled={voice.locked} onClick={() => derive.mutate({})}>
              Als neue Version kopieren
            </Button>
          </div>
          {confirm.error ? <ErrorBox error={confirm.error} compact /> : null}
        </div>
      ) : null}
    </li>
  )
}

// ---------------------------------------------------------------------------- Stimmarten
export interface RoleBrief {
  instruct: string
  sample: string
}

function DesignPanel({ projectId, voice, roleName, brief }: { projectId: string; voice: Voice; roleName: string; brief?: RoleBrief }) {
  const qc = useQueryClient()
  const toast = useToast()
  // Startwerte: zuletzt entworfene Variante, sonst die Stimmvorgabe der Rolle (Besetzungsabgleich)
  const [instruct, setInstruct] = useState(voice.candidates[0]?.instruct ?? (brief?.instruct || ''))
  const [text, setText] = useState(voice.candidates[0]?.text ?? (brief?.sample || `Ich bin ${roleName}. ${DEFAULT_TEST_SENTENCE}`))
  const briefDiffers = !!brief?.instruct && (brief.instruct !== instruct || (!!brief.sample && brief.sample !== text))
  const [count, setCount] = useState(3)
  const job = useJobsOfKind(projectId, 'voice_design', (j) => j.params.voice_id === voice.id)
  const design = useMutation({
    mutationFn: () => voiceApi.design(voice.id, { instruct: instruct.trim(), text: text.trim(), count }),
    onSuccess: (j) => upsertJob(qc, j),
  })
  const select = useMutation({
    mutationFn: (cid: string) => voiceApi.selectCandidate(voice.id, cid),
    onSuccess: () => {
      toast.success('Hörprobe ausgewählt', 'Sie ist jetzt eine neue Version mit exaktem Text. Bestätige die Version, um sie zu nutzen.')
      void qc.invalidateQueries({ queryKey: qk.voices(projectId) })
    },
  })
  const running = isActive(job.active)
  const valid = instruct.trim().length >= 5 && text.trim().length >= 5
  return (
    <div className="space-y-3">
      {briefDiffers && brief ? (
        <p className="flex flex-wrap items-center gap-2 text-xs text-muted" data-testid="brief-differs">
          Die Stimmvorgabe der Rolle weicht von diesen Feldern ab.
          <Button
            size="sm"
            variant="subtle"
            onClick={() => {
              setInstruct(brief.instruct)
              if (brief.sample) setText(brief.sample)
            }}
          >
            Vorgabe übernehmen
          </Button>
        </p>
      ) : null}
      <Field label="Stimme beschreiben" help="Z. B. „Junge Frau, Anfang zwanzig, warm, neugierig, leicht nordisch gefärbt, ruhiges Tempo“. Mindestens 5 Zeichen.">
        {({ id, describedBy }) => (
          <Textarea id={id} aria-describedby={describedBy} value={instruct} onChange={(e) => setInstruct(e.target.value)} rows={2} data-testid="design-instruct" />
        )}
      </Field>
      <Field label="Satz für die Hörproben" help="Dieser exakte Text wird gesprochen und dient später als Referenztext.">
        {({ id, describedBy }) => <Textarea id={id} aria-describedby={describedBy} value={text} onChange={(e) => setText(e.target.value)} rows={2} />}
      </Field>
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Anzahl Varianten">
          {({ id }) => (
            <Select id={id} value={count} onChange={(e) => setCount(Number(e.target.value))} className="w-24">
              {[1, 2, 3, 4, 5, 6].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Button variant="primary" icon={<Wand2 className="size-4" aria-hidden />} disabled={!valid || running} loading={design.isPending || running} onClick={() => design.mutate()}>
          Stimmen entwerfen
        </Button>
      </div>
      {design.error ? <ErrorBox error={design.error} onRetry={() => design.mutate()} /> : null}
      {job.active ? <InlineJob job={job.active} /> : null}
      {job.latest?.status === 'failed' && !job.active ? <InlineJob job={job.latest} /> : null}
      {voice.candidates.length ? (
        <div>
          <p className="hw-eyebrow mb-2">Varianten ({voice.candidates.length})</p>
          <ul className="grid gap-2 sm:grid-cols-2">
            {voice.candidates.map((c, i) => (
              <li key={c.id} className={cn('rounded-xl border p-3', c.selected ? 'border-accent bg-accent-soft/40' : 'border-line bg-surface-1')} data-testid="design-candidate">
                <div className="flex items-center gap-2">
                  <PlayButton track={{ id: `cand:${c.id}`, url: media.candidate(c.id), title: `Variante ${i + 1} – ${voice.name}`, subtitle: c.instruct }} label={`Variante ${i + 1}`} />
                  {c.duration ? <span className="text-xs text-muted">{formatNumber(c.duration, 1)} s</span> : null}
                  <span className="text-xs text-subtle">Seed {c.seed}</span>
                  <div className="flex-1" />
                  {c.selected ? (
                    <Badge tone="accent">Gewählt</Badge>
                  ) : (
                    <Button size="sm" loading={select.isPending && select.variables === c.id} onClick={() => select.mutate(c.id)}>
                      Auswählen
                    </Button>
                  )}
                </div>
                <p className="mt-2 line-clamp-2 text-xs text-muted">„{c.instruct}“</p>
              </li>
            ))}
          </ul>
          {select.error ? <ErrorBox error={select.error} compact /> : null}
        </div>
      ) : null}
    </div>
  )
}

function StandardPanel({
  projectId,
  voice,
  piperVoices,
}: {
  projectId: string
  voice: Voice
  piperVoices: { id: string; label: string }[]
}) {
  const qc = useQueryClient()
  const latest = voice.versions[voice.versions.length - 1]
  const [choice, setChoice] = useState(latest?.standard_voice ?? piperVoices[0]?.id ?? '')
  const create = useMutation({
    mutationFn: () => voiceApi.createVersion(voice.id, { standard_voice: choice }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.voices(projectId) }),
  })
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted">Standardstimmen (Piper) klingen einfacher, sind aber schnell und ideal für Entwürfe.</p>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Standardstimme" className="min-w-[16rem] flex-1">
          {({ id }) => (
            <Select id={id} value={choice} onChange={(e) => setChoice(e.target.value)} data-testid="standard-voice-select">
              {piperVoices.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Button variant="primary" disabled={!choice} loading={create.isPending} onClick={() => create.mutate()}>
          {voice.versions.length ? 'Als neue Version übernehmen' : 'Übernehmen'}
        </Button>
      </div>
      {create.error ? <ErrorBox error={create.error} compact /> : null}
    </div>
  )
}

function ReferencePanel({
  projectId,
  voice,
  clips,
  consentActive,
}: {
  projectId: string
  voice: Voice
  clips: { clip: Clip; speaker: Speaker }[]
  consentActive: boolean
}) {
  const qc = useQueryClient()
  const create = useMutation({
    mutationFn: (clipId: string) => voiceApi.createVersion(voice.id, { clip_id: clipId }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.voices(projectId) }),
  })
  const usedClip = new Set(voice.versions.map((v) => String((v.origin as Record<string, unknown>).clip_id ?? '')))
  if (!clips.length) {
    return (
      <Notice tone="warning" title="Keine Hörproben">
        Für die Sprecher dieser Rolle gibt es keine Hörproben. Ordne der Rolle in Schritt 3 einen Sprecher zu oder füge Hörproben hinzu.
      </Notice>
    )
  }
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted">Wähle die Hörprobe, aus der die Stimme nachgebildet wird. Favoriten aus Schritt 3 stehen oben.</p>
      <ul className="space-y-2">
        {clips.map(({ clip, speaker }) => (
          <li key={clip.id} className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-surface-1 px-3 py-2" data-testid="reference-clip">
            <PlayButton track={clipTrack(clip, speaker)} label="Anhören" />
            {clip.favorite ? <Star className="size-4 fill-warning text-warning" aria-label="Favorit" /> : null}
            <span className="text-xs text-muted">
              {speaker.name} · {formatNumber(clip.duration, 1)} s
            </span>
            <p className="min-w-0 flex-1 truncate text-sm">„{clip.ref_text}“</p>
            {usedClip.has(clip.id) ? <Badge tone="accent">Verwendet</Badge> : null}
            <Button
              size="sm"
              disabled={!consentActive}
              title={consentActive ? undefined : 'Erst nach bestätigter Berechtigung möglich'}
              loading={create.isPending && create.variables === clip.id}
              onClick={() => create.mutate(clip.id)}
            >
              Als Referenz verwenden
            </Button>
          </li>
        ))}
      </ul>
      {!consentActive ? <p className="text-xs text-danger">Ohne bestätigte Berechtigung kann keine Referenzversion angelegt werden.</p> : null}
      {create.error ? <ErrorBox error={create.error} compact /> : null}
    </div>
  )
}

// ---------------------------------------------------------------------------- Editor
export function VoiceEditor({
  projectId,
  voice,
  engines,
  piperVoices,
  roleName,
  brief,
  roleClips,
  consentSlot,
}: {
  projectId: string
  voice: Voice
  engines: TtsEngine[]
  piperVoices: { id: string; label: string }[]
  roleName: string
  /** Stimmvorgabe der Rolle als Startwert für das Stimmdesign. */
  brief?: RoleBrief
  roleClips: { clip: Clip; speaker: Speaker }[]
  consentSlot?: ReactNode
}) {
  const versions = useMemo(() => [...voice.versions].sort((a, b) => b.version - a.version), [voice.versions])
  const [open, setOpen] = useState<string | null>(null)
  const latestId = versions[0]?.id ?? null
  const expanded = open ?? latestId
  const clipById = useMemo(() => new Map(roleClips.map((c) => [c.clip.id, c])), [roleClips])
  const engineOf = (v: VoiceVersion) => engines.find((e) => e.engine === v.engine)
  return (
    <div className="space-y-5">
      {consentSlot}
      {voice.kind === 'design' ? <DesignPanel projectId={projectId} voice={voice} roleName={roleName} brief={brief} /> : null}
      {voice.kind === 'standard' ? <StandardPanel projectId={projectId} voice={voice} piperVoices={piperVoices} /> : null}
      {voice.kind === 'reference' ? (
        <ReferencePanel projectId={projectId} voice={voice} clips={roleClips} consentActive={voice.consent_active && !voice.locked} />
      ) : null}
      {versions.length ? (
        <div>
          <p className="hw-eyebrow mb-2">Versionen ({versions.length})</p>
          <ul className="space-y-2">
            {versions.map((v) => {
              const clipId = String((v.origin as Record<string, unknown>).clip_id ?? '')
              return (
                <VersionRow
                  key={v.id}
                  projectId={projectId}
                  voice={voice}
                  version={v}
                  engine={engineOf(v)}
                  isCurrent={voice.current_version_id === v.id}
                  expanded={expanded === v.id}
                  onToggle={() => setOpen(expanded === v.id ? '' : v.id)}
                  originalClip={clipById.get(clipId) ?? null}
                />
              )
            })}
          </ul>
        </div>
      ) : (
        <p className="flex items-center gap-2 text-sm text-muted">
          <Sparkles className="size-4" aria-hidden /> Noch keine Version – {voice.kind === 'design' ? 'entwirf Varianten und wähle eine aus.' : voice.kind === 'standard' ? 'wähle eine Standardstimme.' : 'wähle eine Hörprobe als Referenz.'}
        </p>
      )}
    </div>
  )
}
