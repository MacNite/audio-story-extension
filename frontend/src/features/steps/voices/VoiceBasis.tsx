import { AudioLines, Star } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { media } from '../../../api/endpoints'
import type { RoleBasis, Voice, VoiceVersion } from '../../../api/types'
import type { Track } from '../../../components/player/PlayerContext'
import { Badge, type Tone } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { Notice } from '../../../components/ui/ErrorBox'
import { stepPath } from '../../project/steps'
import { basisClipTrack, basisView, clipIdOf, clipRange } from './voiceLogic'
import { PlayButton } from './PlayButton'

function BasisCard({
  state,
  tone,
  hint,
  speaker,
  source,
  start,
  end,
  text,
  favorite,
  track,
  messages = [],
}: {
  state: string
  tone: Tone
  hint?: string
  speaker: string
  source: string
  start: number
  end: number
  text: string
  favorite: boolean
  track: Track | null
  messages?: string[]
}) {
  return (
    <div className="space-y-2 rounded-lg border border-line bg-surface-1 p-3" data-testid="basis-card" data-state={state}>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={tone}>{state}</Badge>
        {favorite ? (
          <Badge tone="warning" icon={<Star className="size-3" aria-hidden />}>
            Favorit
          </Badge>
        ) : null}
        <span className="flex-1" />
        {track ? <PlayButton track={track} label="Hörprobe anhören" /> : <Badge tone="danger">Referenzaudio gelöscht</Badge>}
      </div>
      <dl className="grid gap-x-4 gap-y-0.5 text-sm [overflow-wrap:anywhere] sm:grid-cols-[auto_1fr]">
        <dt className="text-muted">Sprecher</dt>
        <dd className="font-medium">{speaker || 'unbekannt'}</dd>
        <dt className="text-muted">Quelle</dt>
        <dd>{source || 'unbekannt'}</dd>
        <dt className="text-muted">Abschnitt</dt>
        <dd className="tabular-nums">{clipRange(start, end)}</dd>
      </dl>
      <p className="text-sm text-fg/90 italic [overflow-wrap:anywhere]">„{text}“</p>
      {messages.map((m) => (
        <p key={m} className="text-sm text-warning">
          {m}
        </p>
      ))}
      {hint ? <p className="text-xs text-muted">{hint}</p> : null}
    </div>
  )
}

function VersionBasisCard({ version, basis, voiceName, state, tone, hint }: { version: VoiceVersion; basis: RoleBasis; voiceName: string; state: string; tone: Tone; hint?: string }) {
  const o = version.origin as Record<string, unknown>
  return (
    <BasisCard
      state={state}
      tone={tone}
      hint={hint}
      speaker={version.basis.speaker_name}
      source={version.basis.source_name}
      start={Number(o.start ?? 0)}
      end={Number(o.end ?? 0)}
      text={version.ref_text ?? ''}
      favorite={!!basis.clips.find((c) => c.id === clipIdOf(version))?.favorite}
      // Immer die gespeicherte Referenz – die Hörprobe in Schritt 3 kann inzwischen anders geschnitten sein
      track={
        version.has_ref_audio
          ? { id: `ref:${version.id}`, url: media.versionReference(version.id), title: `Referenz – ${voiceName}`, subtitle: `Version ${version.version}` }
          : null
      }
      messages={version.basis.messages}
    />
  )
}

/** „Stimmgrundlage aus Schritt 3“: welche konkrete Hörprobe vorgeschlagen, gewählt oder bestätigt ist. */
export function VoiceBasis({
  projectId,
  basis,
  voice,
  engine,
  onSwitch,
}: {
  projectId: string
  basis: RoleBasis
  voice: Voice | undefined
  engine: { ready: boolean; message: string | null }
  /** Altstimme bewusst durch eine Referenzstimme ersetzen */
  onSwitch: () => void
}) {
  const view = basisView(voice, basis)
  const toStep3 = (
    <Link className="text-sm font-medium text-accent-text underline" to={stepPath(projectId, 3)}>
      Zu Schritt 3
    </Link>
  )
  const usable = basis.clips.some((c) => !c.problem)
  const parts: ReactNode[] = []
  if (view.active && voice) {
    parts.push(
      <VersionBasisCard key="active" version={view.active} basis={basis} voiceName={voice.name} state={`Aktuell bestätigt (Version ${view.active.version})`} tone="success" />,
    )
  }
  if (view.pending && voice) {
    parts.push(
      <VersionBasisCard
        key="pending"
        version={view.pending}
        basis={basis}
        voiceName={voice.name}
        state={`Gewählt – noch zu bestätigen (Version ${view.pending.version})`}
        tone="warning"
        hint="Höre dir einen Testsatz an und bestätige die Version unten. Bis dahin gilt die bisher bestätigte Stimme."
      />,
    )
  }
  if (view.legacy && voice) {
    parts.push(
      <Notice
        key="legacy"
        tone="info"
        testId="basis-legacy"
        title={voice.current_version_id ? 'Bestätigte Stimme ohne Hörprobe' : 'Diese Stimme beruht nicht auf einer Hörprobe'}
        action={
          <Button size="sm" variant="secondary" onClick={onSwitch} data-testid="basis-switch">
            Auf Hörprobe umstellen …
          </Button>
        }
      >
        „{voice.name}“ ist eine {voice.kind === 'design' ? 'beschriebene Stimme' : 'Standardstimme'}.{' '}
        {voice.current_version_id
          ? 'Sie bleibt nutzbar und wird nicht automatisch ersetzt.'
          : 'Neue Versionen sind nicht möglich, weil die Rolle Hörproben aus Schritt 3 hat.'}
      </Notice>,
    )
  }
  if (view.suggested) {
    const c = view.suggested
    parts.push(
      <BasisCard
        key="suggested"
        state="Vorgeschlagen"
        tone="accent"
        hint={`${c.favorite ? 'Dein Favorit aus Schritt 3' : 'Beste geeignete Hörprobe dieser Rolle'} – noch nicht ausgewählt. Du kannst unten eine andere Hörprobe nehmen.`}
        speaker={c.speaker_name}
        source={c.source_name}
        start={c.start}
        end={c.end}
        text={c.ref_text}
        favorite={c.favorite}
        track={basisClipTrack(c)}
      />,
    )
  }
  if (!usable) {
    const problems = [...new Set(basis.clips.map((c) => c.problem).filter(Boolean))]
    parts.push(
      <Notice key="none" tone={basis.required ? 'warning' : 'info'} title={basis.message ?? 'Keine geeignete Hörprobe'} testId="basis-missing" action={toStep3}>
        {problems.length
          ? `Gründe: ${problems.join('; ')}.`
          : 'Ohne Hörprobe kannst du dieser Rolle bewusst eine beschriebene oder eine Standardstimme geben.'}
      </Notice>,
    )
  }
  if (basis.required && !engine.ready) {
    parts.push(
      <Notice
        key="engine"
        tone="warning"
        title="Stimmen lassen sich gerade nicht nachbilden"
        testId="basis-engine"
        action={
          <Link className="text-sm font-medium text-accent-text underline" to="/einrichtung">
            Zur Einrichtung
          </Link>
        }
      >
        {engine.message ?? 'Keine Engine mit Stimmklon verfügbar. Es wird keine andere Stimme als Ersatz verwendet.'}
      </Notice>,
    )
  }
  return (
    <section className="space-y-2 rounded-xl border border-line bg-surface-2 p-3" aria-label="Stimmgrundlage aus Schritt 3" data-testid="voice-basis">
      <h4 className="flex items-center gap-2 text-sm font-semibold">
        <AudioLines className="size-4 text-accent-text" aria-hidden /> Stimmgrundlage aus Schritt 3
      </h4>
      {parts}
    </section>
  )
}
