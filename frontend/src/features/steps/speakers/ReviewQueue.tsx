import { useMutation } from '@tanstack/react-query'
import { AudioLines, CheckCheck, Copy, Ear, ListChecks, Play, RefreshCw, Split } from 'lucide-react'
import { useState } from 'react'
import { speakerApi } from '../../../api/endpoints'
import type { ReviewItem, ReviewKind, Source, Speaker } from '../../../api/types'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { EmptyState } from '../../../components/ui/EmptyState'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { useToast } from '../../../components/ui/Toast'
import { formatClock, formatDuration, plural } from '../../../lib/format'
import { sourceTrack } from '../common'
import { REVIEW_LABEL } from './speakerLogic'
import { useSpeakerActions } from './useSpeakerActions'

const ICON: Record<ReviewKind, typeof Split> = { mixed: Split, duplicate: Copy, cross: AudioLines, weak: Ear, open: ListChecks }
const PAGE = 8

/** Wenige Entscheidungen mit der größten Wirkung zuerst; Reihenfolge bestimmt der Server. */
export function ReviewQueue({
  projectId,
  items,
  reliable,
  speakers,
  sources,
  onCompare,
  onSplit,
  onTimeline,
}: {
  projectId: string
  items: ReviewItem[]
  reliable: number
  speakers: Map<string, Speaker>
  sources: Map<string, Source>
  onCompare: (item: ReviewItem) => void
  onSplit: (s: Speaker) => void
  onTimeline: (sourceId: string, at: number) => void
}) {
  const player = usePlayer()
  const toast = useToast()
  const { refreshAll, refreshProfiles } = useSpeakerActions(projectId)
  const [ask, setAsk] = useState(false)
  const [limit, setLimit] = useState(PAGE)
  const verify = useMutation({
    mutationFn: (id: string) => speakerApi.patch(id, { verified: true }),
    onSuccess: () => refreshAll(),
  })
  if (!items.length)
    return (
      <EmptyState icon={<CheckCheck className="size-8" aria-hidden />} title="Nichts zu prüfen">
        Es gibt keine offenen Auffälligkeiten. Namen und Rollen findest du unter „Sprecher & Rollen“.
      </EmptyState>
    )
  const name = (id: string) => speakers.get(id)
  return (
    <div className="space-y-3">
      {reliable > 0 ? (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-success/35 bg-success-soft px-4 py-3 text-sm">
          <p className="min-w-0 flex-1">
            {plural(reliable, 'Paar klingt sehr ähnlich und lässt', 'Paare klingen sehr ähnlich und lassen')} sich in einem Schritt zusammenführen.
          </p>
          <Button size="sm" variant="secondary" icon={<CheckCheck className="size-3.5" aria-hidden />} onClick={() => setAsk(true)} data-testid="accept-reliable">
            Sehr ähnliche zusammenführen …
          </Button>
        </div>
      ) : null}
      <ul className="space-y-2" aria-label="Offene Prüfungen">
        {items.slice(0, limit).map((x) => {
          const Icon = ICON[x.kind]
          const people = x.speaker_ids.map(name).filter((s): s is Speaker => !!s)
          const ex = x.examples?.[0]
          const exSource = ex ? sources.get(ex.source_id) : undefined
          return (
            <li key={x.id} className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-surface-1 px-4 py-3" data-testid="review-item" data-kind={x.kind}>
              <Icon className="size-5 shrink-0 text-muted" aria-hidden />
              <div className="min-w-0 flex-1 basis-64 space-y-1">
                <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-semibold">
                  {REVIEW_LABEL[x.kind]}
                  {x.tier === 'reliable' ? <Badge tone="success">Sehr ähnlich</Badge> : null}
                  {x.status === 'later' ? <Badge>Später</Badge> : x.status === 'unsure' ? <Badge tone="warning">Unsicher</Badge> : null}
                </p>
                {people.length ? (
                  <p className="flex flex-wrap gap-x-3 gap-y-1 text-sm">
                    {people.map((s) => (
                      <span key={s.id} className="inline-flex items-center gap-1.5">
                        <span className="size-2.5 rounded-full" style={{ backgroundColor: s.color }} aria-hidden />
                        {s.name} <span className="text-xs text-subtle">({s.source_name})</span>
                      </span>
                    ))}
                  </p>
                ) : null}
                <p className="text-xs text-muted">
                  {x.reason} <span className="text-subtle">· {formatDuration(x.seconds)}</span>
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                {ex && exSource ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Play className="size-3.5" aria-hidden />}
                    onClick={() => player.playAt(sourceTrack(exSource), ex.start, ex.end)}
                    aria-label={`Auffällige Stelle ab ${formatClock(ex.start)} anhören`}
                  >
                    Anhören
                  </Button>
                ) : null}
                {x.kind === 'duplicate' || x.kind === 'cross' ? (
                  <Button size="sm" variant="primary" onClick={() => onCompare(x)}>
                    Vergleichen
                  </Button>
                ) : x.kind === 'mixed' && people[0] ? (
                  <>
                    <Button size="sm" variant="ghost" loading={verify.isPending && verify.variables === people[0].id} onClick={() => verify.mutate(people[0].id)}>
                      Ist eine Person
                    </Button>
                    <Button size="sm" variant="primary" onClick={() => onSplit(people[0])}>
                      Aufteilen
                    </Button>
                  </>
                ) : x.kind === 'weak' && x.action === 'refresh' ? (
                  <Button size="sm" variant="secondary" icon={<RefreshCw className="size-3.5" aria-hidden />} loading={refreshProfiles.isPending} onClick={() => refreshProfiles.mutate()}>
                    Stimmabdrücke berechnen
                  </Button>
                ) : x.kind === 'weak' && people[0] ? (
                  <Button size="sm" variant="secondary" loading={verify.isPending && verify.variables === people[0].id} onClick={() => verify.mutate(people[0].id)}>
                    Stimmt so
                  </Button>
                ) : x.source_id ? (
                  <Button size="sm" variant="secondary" onClick={() => onTimeline(x.source_id as string, x.start ?? 0)}>
                    In der Zeitleiste zeigen
                  </Button>
                ) : null}
              </div>
            </li>
          )
        })}
      </ul>
      {items.length > limit ? (
        <Button variant="ghost" onClick={() => setLimit((n) => n + 20)}>
          Weitere anzeigen ({items.length - limit})
        </Button>
      ) : null}
      {verify.error ? <ErrorBox error={verify.error} compact /> : null}
      <ConfirmDialog
        open={ask}
        onOpenChange={setAsk}
        title="Sehr ähnliche Stimmen zusammenführen?"
        confirmLabel="Zusammenführen"
        testId="reliable-confirm"
        onConfirm={async () => {
          const r = await speakerApi.acceptReliable(projectId)
          await refreshAll()
          toast.success(
            `${plural(r.merged, 'Paar', 'Paare')} zusammengeführt`,
            r.skipped ? `${plural(r.skipped, 'Paar', 'Paare')} übersprungen, weil es deinen Entscheidungen widerspricht.` : undefined,
          )
        }}
      >
        <ul className="max-h-60 list-disc space-y-1 overflow-y-auto pl-5">
          {items
            .filter((x) => x.tier === 'reliable')
            .map((x) => (
              <li key={x.id}>{x.speaker_ids.map((i) => `${name(i)?.name ?? '?'} (${name(i)?.source_name ?? ''})`).join(' + ')}</li>
            ))}
        </ul>
        <p>Paare, die du als verschieden bestätigt hast, bleiben getrennt. Alles zusammen lässt sich mit einem „Rückgängig“ zurücknehmen.</p>
      </ConfirmDialog>
    </div>
  )
}
