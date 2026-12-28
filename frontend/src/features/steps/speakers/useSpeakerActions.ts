import { hashKey, useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { isApiError } from '../../../api/client'
import { speakerApi } from '../../../api/endpoints'
import { useToast } from '../../../components/ui/Toast'
import { upsertJob } from '../../../hooks/useJobs'

/** Rückgängig und Auffrischen der Sprecherdaten – von mehreren Ansichten genutzt. */
export function useSpeakerActions(projectId: string) {
  const qc = useQueryClient()
  const toast = useToast()
  /** `current`: Abfrage, deren Stand die Serverantwort schon enthält (bei langen Folgen mehrere MB) */
  const refreshAll = (current?: QueryKey) => {
    const skip = current ? hashKey(current) : null
    return qc.invalidateQueries({ queryKey: ['p', projectId], predicate: (q) => q.queryHash !== skip })
  }
  const fail = (e: unknown) => toast.error(isApiError(e) ? e.message : 'Das hat nicht geklappt', isApiError(e) ? e.hint : null)
  const undo = useMutation({
    // Mit Kennung nimmt der Server nur genau den angezeigten Schritt zurück
    mutationFn: (operationId?: string) => speakerApi.undo(projectId, operationId),
    onSuccess: (r) => {
      if (r.job) upsertJob(qc, r.job)
      toast.success('Rückgängig gemacht', r.undone)
      void refreshAll()
    },
    onError: fail,
  })
  const refreshProfiles = useMutation({
    mutationFn: () => speakerApi.refresh(projectId),
    onSuccess: (job) => upsertJob(qc, job),
    onError: fail,
  })
  return { undo, refreshProfiles, refreshAll, fail }
}
