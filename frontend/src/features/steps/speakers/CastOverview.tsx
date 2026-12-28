import { useMutation, useQuery } from '@tanstack/react-query'
import { AlertTriangle, BadgeCheck, Play } from 'lucide-react'
import { useState } from 'react'
import { speakerApi, voiceApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { ReviewItem, Role, Source, Speaker } from '../../../api/types'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Input } from '../../../components/ui/Field'
import { formatDuration, plural } from '../../../lib/format'
import { clipTrack } from '../common'
import { rolesOf } from './speakerLogic'
import { useSpeakerActions } from './useSpeakerActions'

function Aliases({ projectId, speaker }: { projectId: string; speaker: Speaker }) {
  const { refreshAll } = useSpeakerActions(projectId)
  const text = speaker.aliases.join(', ')
  const [draft, setDraft] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (v: string) =>
      speakerApi.patch(speaker.id, { aliases: v.split(',').map((x) => x.trim()).filter(Boolean) }),
    onSuccess: async () => {
      await refreshAll()
      setDraft(null)
    },
  })
  return (
    <>
      <Input
        value={draft ?? text}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => (draft != null && draft !== text ? save.mutate(draft) : setDraft(null))}
        onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
        aria-label={`Weitere Namen von ${speaker.name}, durch Komma getrennt`}
        placeholder="Weitere Namen …"
        className="h-8 py-1 text-sm"
      />
      {save.error ? <ErrorBox error={save.error} compact /> : null}
    </>
  )
}

/** Besetzung der Serie: eine Zeile je Person mit Figuren, Folgen, Proben, Konflikten und Ausgabestimme. */
export function CastOverview({
  projectId,
  speakers,
  roles,
  sources,
  review,
  onReview,
}: {
  projectId: string
  speakers: Speaker[]
  roles: Role[]
  sources: Map<string, Source>
  review: ReviewItem[]
  onReview: () => void
}) {
  const player = usePlayer()
  const { refreshAll } = useSpeakerActions(projectId)
  const voices = useQuery({ queryKey: qk.voices(projectId), queryFn: () => voiceApi.list(projectId) })
  const verify = useMutation({
    mutationFn: (s: Speaker) => speakerApi.patch(s.id, { verified: !s.verified }),
    onSuccess: () => refreshAll(),
  })
  const voiceName = (id: string | null) => voices.data?.voices.find((v) => v.id === id)?.name
  const rows = [...speakers].sort((a, b) => b.sources.length - a.sources.length || b.speech_seconds - a.speech_seconds)
  return (
    <section aria-labelledby="cast-title" className="space-y-3" data-testid="cast-overview">
      <h2 id="cast-title" className="font-display text-xl font-semibold">
        Besetzung der Serie
      </h2>
      <p className="text-sm text-muted">
        Eine Person bleibt über alle Folgen dieselbe. Sie kann mehrere Figuren sprechen, und eine Figur kann mehrere Stimmen haben. Geprüfte
        Personen behalten ihre Zuordnung bei jeder neuen Analyse.
      </p>
      <ul className="space-y-2">
        {rows.map((s) => {
          const linked = rolesOf(roles, s.id)
          const open = review.filter((x) => x.kind !== 'open' && x.speaker_ids.includes(s.id)).length
          return (
            <li key={s.id} className="grid gap-x-4 gap-y-2 rounded-xl border border-line bg-surface-1 p-4 text-sm md:grid-cols-[1.3fr_1fr_1.2fr_auto]" data-testid="cast-row">
              <div className="min-w-0 space-y-1.5">
                <p className="flex flex-wrap items-center gap-2 font-semibold">
                  <span className="size-3 rounded-full" style={{ backgroundColor: s.color }} aria-hidden />
                  <span className="truncate">{s.name}</span>
                </p>
                <Aliases projectId={projectId} speaker={s} />
              </div>
              <div className="min-w-0">
                <p className="text-xs text-subtle">Figuren und Ausgabestimmen</p>
                {linked.length ? (
                  linked.map((r) => (
                    <p key={r.id}>
                      {r.name}
                      {r.confirmed ? '' : ' (Vorschlag)'}
                      <span className="text-muted"> · {voiceName(r.voice_id) ?? 'noch keine Stimme'}</span>
                    </p>
                  ))
                ) : (
                  <p className="text-muted">Keine Figur</p>
                )}
              </div>
              <div className="min-w-0">
                <p className="text-xs text-subtle">Kommt vor in</p>
                {s.sources.length ? (
                  s.sources.slice(0, 4).map((x) => (
                    <p key={x.id} className="truncate">
                      {sources.get(x.id)?.display_name ?? 'Folge'} <span className="text-muted">· {formatDuration(x.seconds)}</span>
                    </p>
                  ))
                ) : (
                  <p className="text-muted">keiner Folge</p>
                )}
                {s.sources.length > 4 ? <p className="text-muted">und {plural(s.sources.length - 4, 'weiteren Folge', 'weiteren Folgen')}</p> : null}
              </div>
              <div className="flex flex-wrap items-start gap-2 md:flex-col md:items-end">
                {s.clips[0] ? (
                  <Button size="sm" variant="ghost" icon={<Play className="size-3.5" aria-hidden />} onClick={() => player.load(clipTrack(s.clips[0], s), { autoplay: true })}>
                    {plural(s.clips.length, 'Hörprobe', 'Hörproben')}
                  </Button>
                ) : null}
                <Button
                  size="sm"
                  variant={s.verified ? 'secondary' : 'ghost'}
                  aria-pressed={s.verified}
                  icon={<BadgeCheck className="size-3.5" aria-hidden />}
                  loading={verify.isPending && verify.variables?.id === s.id}
                  onClick={() => verify.mutate(s)}
                >
                  {s.verified ? 'Geprüft' : 'Als geprüft markieren'}
                </Button>
                {open ? (
                  <button type="button" onClick={onReview}>
                    <Badge tone="warning" icon={<AlertTriangle className="size-3" aria-hidden />}>
                      {plural(open, 'offene Prüfung', 'offene Prüfungen')}
                    </Badge>
                  </button>
                ) : null}
              </div>
            </li>
          )
        })}
      </ul>
      {verify.error ? <ErrorBox error={verify.error} compact /> : null}
    </section>
  )
}
