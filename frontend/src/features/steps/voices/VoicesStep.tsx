import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, AudioLines, Cpu, FlaskConical, Library, Lock, MoreHorizontal, PenLine, Trash2, UserRoundCheck, Wand2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import { sourceApi, speakerApi, systemApi, voiceApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Role, RoleBasis, Speaker, TtsEngine, Voice, VoiceKind } from '../../../api/types'
import { Badge } from '../../../components/ui/Badge'
import { Button, IconButton } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { Select } from '../../../components/ui/Field'
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from '../../../components/ui/Menu'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { useSave } from '../../../hooks/useSave'
import { cn } from '../../../lib/cn'
import { StepHeader } from '../../project/StepHeader'
import type { StepProps } from '../../project/stepProps'
import { stepPath } from '../../project/steps'
import { ToolPortal } from '../../project/ToolSlot'
import { CastingPanel } from './CastingPanel'
import { roleAnchor } from './castingLogic'
import { ConsentPanel } from './ConsentPanel'
import { VoiceBasis } from './VoiceBasis'
import { VoiceEditor } from './VoiceEditor'
import { DELETE_LIMITS, describeDeletion, REFERENCE_DELETE_SCOPE } from './voiceLogic'

const KIND_LABEL: Record<VoiceKind, string> = {
  design: 'Beschriebene Stimme',
  standard: 'Standardstimme',
  reference: 'Referenzstimme',
}

const KIND_ICON: Record<VoiceKind, typeof Wand2> = {
  design: Wand2,
  standard: Library,
  reference: AudioLines,
}

function EnginesPanel({ engines, loading, error }: { engines: TtsEngine[] | undefined; loading: boolean; error: unknown }) {
  return (
    <section className="space-y-3 rounded-xl border border-line bg-surface-1 p-4 text-sm" aria-labelledby="engines-title" data-testid="engines-panel">
      <h3 id="engines-title" className="flex items-center gap-2 font-semibold">
        <Cpu className="size-4 text-info" aria-hidden /> Sprachsynthese-Engines
      </h3>
      {loading ? <Spinner /> : null}
      {error ? <ErrorBox error={error} compact /> : null}
      {engines && !engines.length ? (
        <p className="text-muted">Kein TTS-Worker meldet Engines. Prüfe den Systemstatus oben rechts.</p>
      ) : null}
      <ul className="space-y-3">
        {(engines ?? []).map((e) => (
          <li key={e.engine} className="space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium">{e.label}</span>
              {e.available ? <Badge tone="success">Verfügbar</Badge> : <Badge tone="danger">Nicht verfügbar</Badge>}
              {e.test_only ? <Badge tone="warning" icon={<FlaskConical className="size-3" aria-hidden />}>Nur Test</Badge> : null}
            </div>
            <p className="text-xs text-muted">
              {[e.design && 'Stimmdesign', e.clone && 'Referenzstimme', e.standard && 'Standardstimmen'].filter(Boolean).join(' · ') || 'keine Fähigkeiten'}
              {e.languages.length ? ` · ${e.languages.join(', ')}` : ''}
            </p>
            {e.params.length ? <p className="text-xs text-subtle">Einstellbar: {e.params.map((p) => p.label).join(', ')}</p> : null}
            {e.cpu_note ? <p className="text-xs text-subtle">{e.cpu_note}</p> : null}
            {!e.available && e.unavailable_reason ? <p className="text-xs text-danger">{e.unavailable_reason}</p> : null}
          </li>
        ))}
      </ul>
    </section>
  )
}

const NO_BASIS: RoleBasis = {
  required: false,
  suggested_clip_id: null,
  message: 'Keine geeignete Hörprobe – bitte in Schritt 3 zuordnen/erstellen',
  clips: [],
}

function KindChooser({
  role,
  basis,
  cloneEngine,
  engines,
  existing,
  onCreate,
  onAssign,
  busy,
}: {
  role: Role
  basis: RoleBasis
  cloneEngine: { ready: boolean; message: string | null }
  engines: TtsEngine[]
  existing: Voice[]
  onCreate: (kind: VoiceKind) => void
  onAssign: (voiceId: string) => void
  busy: VoiceKind | null
}) {
  const can = (k: 'design' | 'standard') => engines.some((e) => e[k] && e.available)
  const reference = {
    kind: 'reference' as const,
    title: 'Referenzstimme aus Hörprobe (Schritt 3)',
    text: 'Bildet die Originalstimme aus einer Hörprobe dieser Rolle nach – nur mit deiner ausdrücklichen Berechtigung.',
    ok: cloneEngine.ready && !!basis.suggested_clip_id,
    why: basis.suggested_clip_id ? (cloneEngine.message ?? 'Keine Engine mit Stimmklon verfügbar.') : (basis.message ?? 'Keine geeignete Hörprobe.'),
  }
  // Mit Hörproben ist die Referenzstimme verbindlich; Design und Standard gibt es nur ohne sie (Server prüft ebenso)
  const options: { kind: VoiceKind; title: string; text: string; ok: boolean; why?: string }[] = basis.required
    ? [reference]
    : [
        {
          kind: 'design',
          title: 'Neue Stimme beschreiben',
          text: 'Beschreibe Alter, Klang und Art – du bekommst mehrere Varianten zur Auswahl.',
          ok: can('design'),
          why: 'Keine Engine mit Stimmdesign verfügbar.',
        },
        {
          kind: 'standard',
          title: 'Standardstimme',
          text: 'Schnelle Piper-Stimme – gut für Entwürfe und Nebenfiguren.',
          ok: can('standard'),
          why: 'Keine Engine mit Standardstimmen verfügbar.',
        },
        reference,
      ]
  return (
    <div className="space-y-3">
      <div className={cn('grid gap-2', !basis.required && 'md:grid-cols-3')}>
        {options.map((o) => {
          const Icon = KIND_ICON[o.kind]
          return (
            <button
              key={o.kind}
              type="button"
              disabled={!o.ok || !!busy}
              onClick={() => onCreate(o.kind)}
              className={cn(
                'flex flex-col items-start gap-1.5 rounded-xl border p-3 text-left transition-colors hover:border-accent hover:bg-accent-soft/40 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:border-line disabled:hover:bg-surface-1',
                basis.required ? 'border-accent bg-accent-soft/40' : 'border-line bg-surface-1',
              )}
              data-testid={`choose-${o.kind}`}
              aria-label={`${o.title} für ${role.name}`}
            >
              <span className="flex items-center gap-2 font-semibold">
                <Icon className="size-4 text-accent-text" aria-hidden /> {o.title}
              </span>
              <span className="text-xs text-muted">{o.text}</span>
              {!o.ok && o.why ? <span className="text-xs text-danger">{o.why}</span> : null}
              {busy === o.kind ? <Spinner label="Wird angelegt …" /> : null}
            </button>
          )
        })}
      </div>
      {basis.required ? (
        <p className="text-xs text-muted">Beschriebene und Standardstimmen gibt es nur für Rollen ohne Hörprobe aus Schritt 3.</p>
      ) : null}
      {existing.length ? (
        <label className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted">oder vorhandene Stimme verwenden:</span>
          <Select className="w-auto py-1.5" value="" onChange={(e) => e.target.value && onAssign(e.target.value)} aria-label={`Vorhandene Stimme für ${role.name}`}>
            <option value="">Stimme wählen …</option>
            {existing.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name} ({KIND_LABEL[v.kind]})
              </option>
            ))}
          </Select>
        </label>
      ) : null}
    </div>
  )
}

function voiceState(v: Voice | undefined): { tone: 'success' | 'warning' | 'danger' | 'neutral'; label: string } {
  if (!v) return { tone: 'neutral', label: 'Keine Stimme' }
  if (v.locked) return { tone: 'danger', label: 'Gesperrt' }
  if (!v.current_version_id) return { tone: 'warning', label: 'Nicht bestätigt' }
  const cur = v.versions.find((x) => x.id === v.current_version_id)
  return { tone: 'success', label: `Version ${cur?.version ?? '?'} bestätigt` }
}

function RoleVoiceCard({
  projectId,
  projectTitle,
  role,
  voice,
  voices,
  speakers,
  engines,
  piperVoices,
  statement,
  basis,
  cloneEngine,
}: {
  projectId: string
  projectTitle: string
  role: Role
  voice: Voice | undefined
  voices: Voice[]
  speakers: Speaker[]
  engines: TtsEngine[]
  piperVoices: { id: string; label: string }[]
  statement: string
  basis: RoleBasis
  cloneEngine: { ready: boolean; message: string | null }
}) {
  const qc = useQueryClient()
  const save = useSave()
  const toast = useToast()
  const sources = useQuery({ queryKey: qk.sources(projectId), queryFn: () => sourceApi.list(projectId) })
  const [del, setDel] = useState(false)
  const [switching, setSwitching] = useState(false)
  const roleSpeakers = speakers.filter((s) => role.speaker_ids.includes(s.id))
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: qk.voices(projectId) })
    void qc.invalidateQueries({ queryKey: qk.speakers(projectId) })
    void qc.invalidateQueries({ queryKey: qk.steps(projectId) })
  }
  const create = useMutation({
    mutationFn: (kind: VoiceKind) =>
      voiceApi.create(projectId, {
        name: `${role.name} (${kind === 'design' ? 'Design' : kind === 'standard' ? 'Standard' : 'Referenz'})`,
        kind,
        role_id: role.id,
      }),
    onSuccess: invalidate,
  })
  const assign = (voiceId: string | null) =>
    void save.run(`role-voice:${role.id}`, async () => {
      await speakerApi.patchRole(role.id, { voice_id: voiceId })
      invalidate()
    })
  const state = voiceState(voice)
  const Icon = voice ? KIND_ICON[voice.kind] : UserRoundCheck
  const legacy = !!voice && voice.kind !== 'reference' && basis.required
  const usable = basis.required ? voices.filter((v) => v.kind === 'reference') : voices
  const sharedWith = voice ? voice.roles.filter((r) => r !== role.id).length : 0

  return (
    <article
      id={roleAnchor(role.id)}
      className={cn('hw-card scroll-mt-20 overflow-hidden', voice?.locked && 'border-danger/50')}
      style={{ borderLeftColor: role.color, borderLeftWidth: 4 }}
      data-testid="role-voice-card"
      data-role-name={role.name}
      aria-label={`Rolle ${role.name}`}
    >
      <header className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3">
        <span className="size-3 rounded-full" style={{ backgroundColor: role.color }} aria-hidden />
        <div className="min-w-[min(100%,14rem)] flex-1">
          <h3 className="font-display text-lg font-semibold">{role.name}</h3>
          <p className="text-xs text-muted">
            {role.kind === 'narrator' ? 'Erzähler' : 'Figur'}
            {roleSpeakers.length ? ` · gesprochen von ${roleSpeakers.map((s) => s.name).join(', ')}` : ' · kein Sprecher zugeordnet'}
          </p>
        </div>
        {voice ? (
          <span className="flex items-center gap-1.5 text-sm">
            <Icon className="size-4 text-accent-text" aria-hidden />
            <span className="font-medium">{voice.name}</span>
          </span>
        ) : null}
        <Badge tone={state.tone} icon={voice?.locked ? <Lock className="size-3" aria-hidden /> : undefined}>
          {state.label}
        </Badge>
        {voice ? (
          <Menu>
            <MenuTrigger asChild>
              <IconButton size="sm" label={`Stimme von ${role.name} verwalten`}>
                <MoreHorizontal className="size-4" aria-hidden />
              </IconButton>
            </MenuTrigger>
            <MenuContent>
              {legacy ? (
                <MenuItem icon={<AudioLines className="size-4" aria-hidden />} onSelect={() => setSwitching(true)}>
                  Auf Hörprobe umstellen …
                </MenuItem>
              ) : (
                <MenuItem icon={<PenLine className="size-4" aria-hidden />} onSelect={() => assign(null)}>
                  {basis.required ? 'Andere Stimme zuweisen' : 'Andere Stimmart wählen'}
                </MenuItem>
              )}
              <MenuSeparator />
              <MenuItem danger icon={<Trash2 className="size-4" aria-hidden />} onSelect={() => setDel(true)}>
                Stimme löschen
              </MenuItem>
            </MenuContent>
          </Menu>
        ) : null}
      </header>
      <div className="space-y-4 p-4">
        {sharedWith ? <p className="text-xs text-muted">Diese Stimme wird auch von {sharedWith} weiteren Rolle(n) genutzt.</p> : null}
        <VoiceBasis projectId={projectId} basis={basis} voice={voice} engine={cloneEngine} onSwitch={() => setSwitching(true)} />
        {!voice ? (
          <>
            <KindChooser
              role={role}
              basis={basis}
              cloneEngine={cloneEngine}
              engines={engines}
              existing={usable}
              onCreate={(k) => create.mutate(k)}
              onAssign={(id) => assign(id)}
              busy={create.isPending ? (create.variables ?? null) : null}
            />
            {create.error ? <ErrorBox error={create.error} compact /> : null}
          </>
        ) : (
          <VoiceEditor
            projectId={projectId}
            voice={voice}
            engines={engines}
            piperVoices={piperVoices}
            roleName={role.name}
            brief={{ instruct: role.voice_instruct, sample: role.voice_sample }}
            basis={basis}
            consentSlot={
              voice.kind === 'reference' ? (
                <ConsentPanel
                  projectId={projectId}
                  voice={voice}
                  statement={statement}
                  speakers={roleSpeakers.length ? roleSpeakers : speakers}
                  sources={sources.data?.sources ?? []}
                  projectTitle={projectTitle}
                  defaultSpeakerId={basis.clips.find((c) => c.id === basis.suggested_clip_id)?.speaker_id}
                  referenceOnly={basis.required}
                />
              ) : null
            }
          />
        )}
      </div>
      <ConfirmDialog
        open={switching}
        onOpenChange={setSwitching}
        title={`„${role.name}“ auf eine Hörprobe umstellen?`}
        confirmLabel="Umstellen"
        onConfirm={async () => {
          await create.mutateAsync('reference')
        }}
      >
        <p>
          Die Rolle bekommt eine neue Referenzstimme. Danach bestätigst du deine Berechtigung, wählst eine Hörprobe und bestätigst die Version –
          erst dann hat die Rolle wieder eine bestätigte Stimme.
        </p>
        <p className="mt-2">
          „{voice?.name}“ bleibt gespeichert, ebenso fertige Produktionen. Du kannst sie dieser Rolle aber nicht wieder zuweisen, solange die Rolle
          Hörproben hat.
        </p>
      </ConfirmDialog>
      <ConfirmDialog
        open={del}
        onOpenChange={setDel}
        title={`Stimme „${voice?.name ?? ''}“ löschen?`}
        confirmLabel="Stimme löschen"
        danger
        onConfirm={async () => {
          if (!voice) return
          const r = await voiceApi.remove(voice.id)
          invalidate()
          toast.info('Stimme gelöscht', describeDeletion(r))
        }}
      >
        <p>Alle Versionen und Varianten dieser Stimme werden gelöscht. Rollen verlieren die Zuordnung.</p>
        <p className="mt-2">{REFERENCE_DELETE_SCOPE}</p>
        <p className="mt-2 text-sm text-muted">{DELETE_LIMITS}</p>
      </ConfirmDialog>
    </article>
  )
}

export default function VoicesStep({ projectId, project, step }: StepProps) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const toast = useToast()
  const overview = useQuery({ queryKey: qk.speakers(projectId), queryFn: () => speakerApi.overview(projectId) })
  const voicesQ = useQuery({ queryKey: qk.voices(projectId), queryFn: () => voiceApi.list(projectId) })
  const enginesQ = useQuery({ queryKey: qk.ttsEngines, queryFn: () => systemApi.ttsEngines(), staleTime: 60_000 })
  const setup = useQuery({ queryKey: qk.setup, queryFn: () => systemApi.setup(), staleTime: 60_000 })
  const roles = overview.data?.roles ?? []
  const speakers = overview.data?.speakers ?? []
  const voices = useMemo(() => voicesQ.data?.voices ?? [], [voicesQ.data])
  const voiceById = useMemo(() => new Map(voices.map((v) => [v.id, v])), [voices])
  const engines = enginesQ.data ?? []

  const adopt = useMutation({
    mutationFn: () => voiceApi.adopt(projectId),
    onSuccess: () => {
      toast.success('Stimmen übernommen', 'Weiter mit dem Skript.')
      void qc.invalidateQueries({ queryKey: ['p', projectId] })
      navigate(stepPath(projectId, 5))
    },
  })

  const problems = roles
    .map((r) => {
      const v = r.voice_id ? voiceById.get(r.voice_id) : undefined
      if (!v) return `${r.name}: keine Stimme`
      if (v.locked) return `${r.name}: Stimme gesperrt`
      if (!v.current_version_id) return `${r.name}: Stimme nicht bestätigt`
      return null
    })
    .filter(Boolean) as string[]
  const blockReason = !roles.length ? 'Lege zuerst in Schritt 3 Rollen an.' : problems.length ? `Noch offen: ${problems.join('; ')}` : null
  const adopted = !!project.voices_adopted_at && step?.status === 'fertig'

  const primary = (
    <div className="flex flex-wrap gap-2 sm:justify-end">
      {adopted ? (
        <Button variant="secondary" size="lg" iconRight={<ArrowRight className="size-4" aria-hidden />} onClick={() => navigate(stepPath(projectId, 5))}>
          Zum Skript
        </Button>
      ) : null}
      <Button
        variant={adopted ? 'secondary' : 'primary'}
        size="lg"
        disabled={!!blockReason}
        loading={adopt.isPending}
        onClick={() => adopt.mutate()}
        iconRight={adopted ? undefined : <ArrowRight className="size-4" aria-hidden />}
      >
        {adopted ? 'Erneut übernehmen' : 'Stimmen übernehmen'}
      </Button>
    </div>
  )

  return (
    <div className="space-y-6">
      <StepHeader n={4} info={step} projectId={projectId} actions={primary}>
        Gib jeder Rolle eine Ausgabestimme. Rollen mit Hörproben aus Schritt 3 werden – mit deiner Berechtigung – daraus nachgebildet; Rollen ohne
        Hörprobe bekommen eine beschriebene oder eine Standardstimme. Jede bestätigte Version ist unveränderlich und nachvollziehbar.
      </StepHeader>
      <ToolPortal>
        <EnginesPanel engines={enginesQ.data} loading={enginesQ.isPending} error={enginesQ.error} />
      </ToolPortal>
      {voicesQ.data?.test_mode ? (
        <Notice tone="warning" icon={<FlaskConical className="size-4" aria-hidden />} title="Testmodus">
          Alle Stimmen werden mit der deterministischen Test-Engine erzeugt – das sind Testtöne, keine echte Sprache.
        </Notice>
      ) : null}
      <CastingPanel projectId={projectId} />
      {blockReason && roles.length ? (
        <p className="text-sm text-muted" data-testid="block-reason">
          {blockReason}
        </p>
      ) : null}
      {adopt.error ? <ErrorBox error={adopt.error} onRetry={() => adopt.mutate()} /> : null}
      {overview.isPending || voicesQ.isPending ? <Spinner label="Rollen und Stimmen werden geladen …" /> : null}
      {overview.error ? <ErrorBox error={overview.error} onRetry={() => void overview.refetch()} /> : null}
      {voicesQ.error ? <ErrorBox error={voicesQ.error} onRetry={() => void voicesQ.refetch()} /> : null}
      {overview.data && !roles.length ? (
        <EmptyState title="Noch keine Rollen" action={<Button onClick={() => navigate(stepPath(projectId, 3))}>Zu Sprecher & Hörproben</Button>}>
          Stimmen werden Rollen zugewiesen. Lege die Rollen in Schritt 3 an oder übernimm Figuren der Serienbibel oben im
          Besetzungsabgleich.
        </EmptyState>
      ) : null}
      {voicesQ.data && overview.data ? (
        <div className="space-y-5">
          {roles.map((r) => (
            <RoleVoiceCard
              key={r.id}
              projectId={projectId}
              projectTitle={project.title}
              role={r}
              voice={r.voice_id ? voiceById.get(r.voice_id) : undefined}
              voices={voices}
              speakers={speakers}
              engines={engines}
              piperVoices={setup.data?.piper_voices ?? []}
              statement={voicesQ.data.consent_statement}
              basis={voicesQ.data.role_basis?.[r.id] ?? NO_BASIS}
              cloneEngine={voicesQ.data.clone_engine ?? { ready: false, message: null }}
            />
          ))}
        </div>
      ) : null}
    </div>
  )
}
