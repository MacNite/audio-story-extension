import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Ear, Play } from 'lucide-react'
import { media, productionApi } from '../../../api/endpoints'
import { qk } from '../../../api/keys'
import type { InsertEntry } from '../../../api/resources'
import { InlineJob } from '../../../components/jobs/JobCard'
import { usePlayer } from '../../../components/player/PlayerContext'
import { Button } from '../../../components/ui/Button'
import { ErrorBox } from '../../../components/ui/ErrorBox'
import { isActive, upsertJob, useJob } from '../../../hooks/useJobs'
import { useSaveActions } from '../../../hooks/useSave'
import { flushForPreview } from './cueSaves'

/** Hörprobe eines Übergangs: gesprochener Text davor, die Audioressource, gesprochener Text danach. */
export function BoundaryPreview({
  projectId,
  versionId,
  entry,
  scriptOnly,
}: {
  projectId: string
  versionId: string
  entry: InsertEntry
  scriptOnly: boolean
}) {
  const qc = useQueryClient()
  const player = usePlayer()
  const save = useSaveActions()
  const start = useMutation({
    mutationFn: async () => {
      await flushForPreview(save, versionId)
      return productionApi.preview(projectId, versionId, { insert: `${entry.key}@${entry.anchor}`, script_only: scriptOnly })
    },
    onSuccess: (j) => upsertJob(qc, j),
  })
  const job = useJob(start.data?.id).data ?? start.data ?? null
  const prodId = job?.status === 'succeeded' ? String(job.result.production_id ?? '') : ''
  const result = useQuery({ queryKey: qk.production(projectId, prodId), queryFn: () => productionApi.get(prodId), enabled: !!prodId })
  const exp = result.data?.exports[0]
  return (
    <div className="flex flex-col items-start gap-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Button
          size="sm"
          variant="ghost"
          icon={<Ear className="size-3.5" aria-hidden />}
          loading={start.isPending || isActive(job)}
          onClick={() => start.mutate()}
          aria-label={`Übergang mit „${entry.title}“ vorbereiten`}
          data-testid="boundary-preview"
        >
          {exp ? 'Neu erzeugen' : 'Übergang anhören'}
        </Button>
        {exp ? (
          <Button
            size="sm"
            icon={<Play className="size-3.5" aria-hidden />}
            onClick={() =>
              player.load(
                { id: `export:${exp.id}`, url: media.export(exp.id), title: `Übergang: ${entry.title}`, duration: exp.duration ?? undefined },
                { autoplay: true },
              )
            }
            data-testid="play-boundary"
          >
            Abspielen
          </Button>
        ) : null}
      </div>
      {job && (isActive(job) || job.status === 'failed') ? <InlineJob job={job} /> : null}
      {start.error ? <ErrorBox error={start.error} compact /> : null}
    </div>
  )
}
