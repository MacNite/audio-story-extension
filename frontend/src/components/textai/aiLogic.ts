/** Hilfen für Text-KI-Aufträge (ohne Komponenten). */
import { ApiError } from '../../api/client'
import type { AiJobKind, TaskRunSummary } from '../../api/textai'
import type { Job } from '../../api/types'

export const AI_JOB_KINDS: readonly AiJobKind[] = [
  'suggest_roles',
  'voice_briefs',
  'bible',
  'outline',
  'scenes',
  'rewrite_scene',
  'sound_design',
]

export function isAiJobKind(kind: string): kind is AiJobKind {
  return (AI_JOB_KINDS as readonly string[]).includes(kind)
}

/**
 * Läuft dieser Auftrag über die Text-KI (Plan → Vorschau → Freigabe)? Die Geräuschplanung aus
 * Regieanweisungen (`sound_method: directions`) ist regelbasiert und braucht keine Freigabe.
 */
export function isAiJob(job: Pick<Job, 'kind' | 'params'>): boolean {
  if (!isAiJobKind(job.kind)) return false
  return !(job.kind === 'sound_design' && (job.params ?? {}).sound_method === 'directions')
}

/**
 * Vom Nutzer gesetzte Auftragsparameter. Interne `_…`-Felder und serverseitige Steuerangaben des
 * Soundstudios (`sound_…`) gehören nicht zum Freigabeumfang und bleiben beim Server.
 */
export function userParams(job: Pick<Job, 'params'>): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(job.params ?? {}).filter(([k]) => !k.startsWith('_') && !k.startsWith('sound_')),
  )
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
  voice_briefs: 'Stimmen beschreiben',
  chapter_notes: 'Kapitel analysieren',
  series_bible: 'Serienbibel zusammenführen',
  outline: 'Handlung planen',
  scenes: 'Szenen schreiben',
  rewrite_scene: 'Szene überarbeiten',
  sound_design: 'Vertonung planen',
}

export function taskLabel(task: string): string {
  return TASK_LABEL[task] ?? task
}

