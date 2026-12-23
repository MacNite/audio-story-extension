import { useMutation, useQuery } from '@tanstack/react-query'
import { AlertTriangle, Clock, Combine, HelpCircle, Play, Split, Users } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { speakerApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { Role, Source, Speaker, SpeakerMatch, VoiceExample } from '../../../api/types'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { Dialog } from '../../../components/ui/Dialog'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { Checkbox, Segmented } from '../../../components/ui/Field'
import { Spinner } from '../../../components/ui/Spinner'
import { useToast } from '../../../components/ui/Toast'
import { cn } from '../../../lib/cn'
import { formatClock, formatDuration, plural } from '../../../lib/format'
import { voiceTrack } from '../common'
import { mergeTarget, rolesOf } from './speakerLogic'
import { useSpeakerActions } from './useSpeakerActions'

/** Zwei Stimmen direkt vergleichen und entscheiden. Tasten: A/B hören, G/V/U/S entscheiden. */
export function CompareDialog({
  projectId,
  a,
  b,
  match,
  roles,
  sources,
  dialogueIds,
  position,
  onClose,
  onDecided,
  onSplit,
}: {
  projectId: string
  a: Speaker
  b: Speaker
  match?: SpeakerMatch
  roles: Role[]
  sources: Map<string, Source>
  /** Quellen mit vorhandener Dialogspur */
  dialogueIds: Set<string>
  position?: string
  onClose: () => void
  onDecided: () => void
  onSplit: (s: Speaker) => void
}) {
  const player = usePlayer()
  const toast = useToast()
  const { refreshAll } = useSpeakerActions(projectId)
  const [override, setOverride] = useState(false)
  const [track, setTrack] = useState<'original' | 'dialogue'>('original')
  const next = useRef<Record<string, number>>({})
  const q = useQuery({ queryKey: qk.speakerCompare(projectId, a.id, b.id), queryFn: () => speakerApi.compare(a.id, b.id) })
  const preview = q.data?.preview
  const conflicts = preview?.conflicts ?? []
  const [target, other] = mergeTarget(a, b)
  const examples = useCallback((id: string) => q.data?.sides.find((s) => s.id === id)?.examples ?? [], [q.data])
  const canDialogue = (q.data?.sides ?? []).some((s) => s.examples.some((e) => dialogueIds.has(e.source_id)))

  const playExample = (e: VoiceExample) => {
    const src = sources.get(e.source_id)
    if (src) player.playAt(voiceTrack(src, track === 'dialogue' && dialogueIds.has(src.id)), e.start, e.end)
  }
  const playNext = (id: string) => {
    const list = examples(id)
    if (!list.length) return
    const i = next.current[id] ?? 0
    next.current[id] = i + 1
    playExample(list[i % list.length])
  }

  const decide = useMutation({
    mutationFn: async (d: 'same' | 'different' | 'unsure' | 'later') => {
      if (d === 'same') await speakerApi.merge(target.id, [other.id], override)
      else if (d === 'different') await speakerApi.different(a.id, b.id)
      else if (match) await speakerApi.decideMatch(match.id, d)
      return d
    },
    onSuccess: (d) => {
      player.pause()
      toast.success(
        {
          same: `„${other.name}“ gehört jetzt zu „${target.name}“`,
          different: 'Als verschiedene Stimmen gemerkt',
          unsure: 'Als unsicher zurückgestellt',
          later: 'Für später zurückgestellt',
        }[d],
      )
      void refreshAll()
      onDecided()
    },
  })
  const blocked = decide.isPending || !q.data
  const sameBlocked = blocked || (conflicts.length > 0 && !override)

  const onKey = (e: KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|SELECT|TEXTAREA)$/.test((e.target as HTMLElement).tagName)) return
    const k = e.key.toLowerCase()
    const act: Record<string, () => void> = {
      a: () => playNext(a.id),
      b: () => playNext(b.id),
      g: () => !sameBlocked && decide.mutate('same'),
      v: () => !blocked && decide.mutate('different'),
      u: () => !blocked && match && decide.mutate('unsure'),
      s: () => !blocked && match && decide.mutate('later'),
    }
    if (act[k]) {
      e.preventDefault()
      act[k]()
    }
  }
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => box.current?.focus(), [a.id, b.id])

  const side = (s: Speaker, key: 'A' | 'B') => {
    const names = rolesOf(roles, s.id).map((r) => r.name)
    return (
      <section
        key={s.id}
        aria-label={`Stimme ${key}: ${s.name}`}
        className="space-y-3 rounded-xl border border-line bg-surface-2 p-4"
        style={{ borderTopColor: s.color, borderTopWidth: 4 }}
        data-testid={`compare-${key.toLowerCase()}`}
      >
        <div>
          <p className="flex flex-wrap items-center gap-2 font-display text-lg font-semibold">
            {s.name} {s.verified ? <Badge tone="success">Geprüft</Badge> : null}
          </p>
          <p className="text-xs text-muted">
            {plural(s.sources.length, 'Folge', 'Folgen')} · {formatDuration(s.speech_seconds)} · {names.length ? names.join(', ') : 'keine Rolle'}
          </p>
        </div>
        <Button variant="secondary" className="w-full" icon={<Play className="size-4" aria-hidden />} disabled={!examples(s.id).length} onClick={() => playNext(s.id)}>
          {key} anhören <kbd className="ml-1 rounded border border-line px-1 text-xs text-subtle">{key}</kbd>
        </Button>
        <ul className="flex flex-wrap gap-1.5">
          {examples(s.id).map((e) => (
            <li key={`${e.source_id}-${e.start}`}>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => playExample(e)}
                title={sources.get(e.source_id)?.display_name}
                aria-label={`Beispiel aus „${sources.get(e.source_id)?.display_name ?? ''}“ ab ${formatClock(e.start)}`}
              >
                <span className="max-w-32 truncate text-xs text-muted">{sources.get(e.source_id)?.display_name}</span> {formatClock(e.start)}
              </Button>
            </li>
          ))}
          {q.data && !examples(s.id).length ? <li className="text-sm text-muted">Keine Hörbeispiele vorhanden.</li> : null}
        </ul>
        <Button size="sm" variant="ghost" icon={<Split className="size-3.5" aria-hidden />} onClick={() => onSplit(s)}>
          Aufteilen …
        </Button>
      </section>
    )
  }

  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Ist das dieselbe Stimme?"
      description={position ? `Vergleich ${position} – höre beide Seiten an und entscheide.` : 'Höre beide Seiten an und entscheide.'}
      size="lg"
      testId="compare-dialog"
      footer={
        <div className="flex w-full flex-wrap justify-end gap-2">
          {match ? (
            <>
              <Button variant="ghost" icon={<Clock className="size-4" aria-hidden />} disabled={blocked} onClick={() => decide.mutate('later')}>
                Später prüfen
              </Button>
              <Button variant="ghost" icon={<HelpCircle className="size-4" aria-hidden />} disabled={blocked} onClick={() => decide.mutate('unsure')}>
                Unsicher
              </Button>
            </>
          ) : null}
          <Button variant="secondary" icon={<Users className="size-4" aria-hidden />} disabled={blocked} onClick={() => decide.mutate('different')}>
            Unterschiedliche Stimmen
          </Button>
          <Button variant="primary" icon={<Combine className="size-4" aria-hidden />} disabled={sameBlocked} loading={decide.isPending && decide.variables === 'same'} onClick={() => decide.mutate('same')}>
            Gleiche Stimme – zusammenführen
          </Button>
        </div>
      }
    >
      <div ref={box} tabIndex={-1} onKeyDown={onKey} className="space-y-4 outline-none">
        {q.isPending ? <Spinner label="Hörbeispiele werden geladen …" /> : null}
        {q.error ? <ErrorBox error={q.error} onRetry={() => void q.refetch()} /> : null}
        {canDialogue ? (
          <Segmented
            size="sm"
            label="Tonspur"
            value={track}
            options={[
              { value: 'original', label: 'Original' },
              { value: 'dialogue', label: 'Dialogspur' },
            ]}
            onChange={setTrack}
          />
        ) : null}
        <div className="grid gap-3 sm:grid-cols-2">
          {side(a, 'A')}
          {side(b, 'B')}
        </div>
        {preview ? (
          <div className="space-y-2 text-sm">
            {match?.tier === 'reliable' ? <Badge tone="success">Klingt sehr ähnlich</Badge> : match ? <Badge tone="warning">Ähnlich, aber nicht eindeutig</Badge> : null}
            {[...conflicts, ...preview.warnings].map((w) => (
              <p key={w} className={cn('flex items-start gap-2', conflicts.includes(w) ? 'text-danger' : 'text-warning')}>
                <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden /> {w}
              </p>
            ))}
            {conflicts.length ? (
              <Checkbox checked={override} onCheckedChange={setOverride} label="Ich hebe diese frühere Entscheidung auf." testId="merge-override" />
            ) : null}
            <p className="text-muted">
              Beim Zusammenführen gehen {plural(preview.moved_segments, 'Abschnitt', 'Abschnitte')} von „{other.name}“ an „{target.name}“
              {preview.roles.length ? ` (Rollen: ${preview.roles.join(', ')})` : ''}. Das lässt sich mit „Rückgängig“ zurücknehmen.
            </p>
          </div>
        ) : null}
        {decide.error ? <ErrorBox error={decide.error} compact /> : null}
      </div>
    </Dialog>
  )
}
