/** Hilfen für Text-KI-Aufträge (ohne Komponenten). */
import { ApiError } from '../../api/client'
import type { AiJobKind, TaskRunSummary } from '../../api/textai'
import type { Job } from '../../api/types'

export const AI_JOB_KINDS: readonly AiJobKind[] = ['suggest_roles', 'bible', 'outline', 'scenes', 'rewrite_scene']

export function isAiJobKind(kind: string): kind is AiJobKind {
  return (AI_JOB_KINDS as readonly string[]).includes(kind)
}

/** Vom Nutzer gesetzte Auftragsparameter (interne `_…`-Felder bleiben beim Server). */
export function userParams(job: Pick<Job, 'params'>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(job.params ?? {}).filter(([k]) => !k.startsWith('_')))
}

export function apiCode(err: unknown): string | null {
  if (err instanceof ApiError && err.body && typeof err.body === 'object') {
    const c = (err.body as { code?: unknown }).code
    return typeof c === 'string' ? c : null
  }
  return null
}

export function apiRemedy(err: unknown): string | null {
  if (err instanceof ApiError && err.body && typeof err.body === 'object') {
    const r = (err.body as { remedy?: unknown }).remedy
    return typeof r === 'string' ? r : null
  }
  return null
}

export function projectAiPath(projectId: string): string {
  return `/projekte/${encodeURIComponent(projectId)}/ki`
}

/** „Gewählt“ vs. „tatsächlich verwendet“ aus dem Auftragsergebnis. */
export function usedSummaries(job: Pick<Job, 'result'>): TaskRunSummary[] {
  const r = (job.result ?? {}) as { textai?: unknown }
  return Array.isArray(r.textai) ? (r.textai as TaskRunSummary[]) : []
}

const TASK_LABEL: Record<string, string> = {
  suggest_roles: 'Rollen vorschlagen',
  chapter_notes: 'Kapitel analysieren',
  series_bible: 'Serienbibel zusammenführen',
  outline: 'Handlung planen',
  scenes: 'Szenen schreiben',
  rewrite_scene: 'Szene überarbeiten',
}

export function taskLabel(task: string): string {
  return TASK_LABEL[task] ?? task
}

