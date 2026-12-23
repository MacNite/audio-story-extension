import { useMutation, useQueryClient } from '@tanstack/react-query'
import { isApiError } from '../../../api/client'
import { speakerApi } from '../../../api/endpoints'
import { useToast } from '../../../components/ui/Toast'
import { upsertJob } from '../../../hooks/useJobs'

/** Rückgängig und Auffrischen der Sprecherdaten – von mehreren Ansichten genutzt. */
export function useSpeakerActions(projectId: string) {
  const qc = useQueryClient()
  const toast = useToast()
  const refreshAll = () => qc.invalidateQueries({ queryKey: ['p', projectId] })
  const fail = (e: unknown) => toast.error(isApiError(e) ? e.message : 'Das hat nicht geklappt', isApiError(e) ? e.hint : null)
  const undo = useMutation({
    mutationFn: () => speakerApi.undo(projectId),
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
