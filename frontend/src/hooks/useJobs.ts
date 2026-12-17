import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { jobApi } from '../api/endpoints'
import { qk } from '../api/keys'
import { ACTIVE_JOB_STATES, TERMINAL_JOB_STATES, type Job } from '../api/types'

export function isActive(job: Pick<Job, 'status'> | null | undefined): boolean {
  return !!job && ACTIVE_JOB_STATES.includes(job.status)
}

export function isTerminal(job: Pick<Job, 'status'> | null | undefined): boolean {
  return !!job && TERMINAL_JOB_STATES.includes(job.status)
}

/** Auftrag in die Projektliste übernehmen (neueste zuerst). */
export function upsertJob(qc: QueryClient, job: Job): void {
  qc.setQueryData<Job>(qk.job(job.id), job)
  if (!job.project_id) {
    qc.setQueryData<Job[]>(qk.globalJobs, (prev) => mergeJob(prev, job))
    return
  }
  qc.setQueryData<Job[]>(qk.jobs(job.project_id), (prev) => mergeJob(prev, job))
}

export function mergeJob(prev: Job[] | undefined, job: Job): Job[] {
  if (!prev) return [job]
  const idx = prev.findIndex((j) => j.id === job.id)
  if (idx >= 0) {
    const next = prev.slice()
    next[idx] = job
    return next
  }
  return [job, ...prev]
}

export function useProjectJobs(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.jobs(projectId ?? '-'),
    queryFn: () => jobApi.list(projectId as string, { limit: 40 }),
    enabled: !!projectId,
    // Sicherheitsnetz zusätzlich zu Live-Ereignissen
    refetchInterval: (q) => ((q.state.data ?? []).some((j) => isActive(j)) ? 5000 : false),
  })
}

/** Aktive/letzte Aufträge einer Art, optional gefiltert. */
export function useJobsOfKind(
  projectId: string | undefined,
  kinds: string | string[],
  match?: (job: Job) => boolean,
): { active: Job | null; latest: Job | null; all: Job[] } {
  const { data } = useProjectJobs(projectId)
  const kindsKey = Array.isArray(kinds) ? kinds.join('|') : kinds
  // `match` ist meist eine Inline-Funktion → nicht memoisieren, die Filterung ist billig
  const ks = kindsKey.split('|')
  const all = (data ?? []).filter((j) => ks.includes(j.kind) && (!match || match(j)))
  return { active: all.find((j) => isActive(j)) ?? null, latest: all[0] ?? null, all }
}

/** Einen einzelnen Auftrag verfolgen (z. B. Testsatz). Fragt ab, solange er aktiv ist. */
export function useJob(jobId: string | null | undefined) {
  const qc = useQueryClient()
  return useQuery({
    queryKey: qk.job(jobId ?? '-'),
    queryFn: async () => {
      const job = await jobApi.get(jobId as string)
      upsertJob(qc, job)
      return job
    },
    enabled: !!jobId,
    refetchInterval: (q) => (q.state.data && isTerminal(q.state.data) ? false : 1500),
  })
}
