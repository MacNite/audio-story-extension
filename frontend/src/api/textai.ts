/**
 * Text-KI: Anbieterprofile, Aufgabenzuordnung, Projekt-Einstellungen, Übertragungsvorschau und Freigaben.
 *
 * Der Browser erhält nie gespeicherte Schlüssel – nur Status und Herkunft. Eingegebene Schlüssel werden
 * einmalig gesendet und danach im Formular gelöscht.
 */
import { api } from './client'
import type { Job } from './types'

const enc = encodeURIComponent

export type ProviderKind = 'ollama' | 'openai' | 'anthropic' | 'gemini' | 'openai_compat'
export type Locality = 'local' | 'external'
export type TextAIMode = 'local' | 'hybrid' | 'external'
export type TaskId =
  | 'suggest_roles'
  | 'voice_briefs'
  | 'chapter_notes'
  | 'series_bible'
  | 'outline'
  | 'scenes'
  | 'rewrite_scene'
  | 'sound_design'
export type AiJobKind =
  | 'suggest_roles'
  | 'voice_briefs'
  | 'bible'
  | 'outline'
  | 'scenes'
  | 'rewrite_scene'
  | 'sound_design'
export type DataScope = 'local_only' | 'summaries' | 'excerpts'

export const TASK_ORDER: TaskId[] = [
  'suggest_roles',
  'voice_briefs',
  'chapter_notes',
  'series_bible',
  'outline',
  'scenes',
  'rewrite_scene',
  'sound_design',
]
export const JOB_TASKS: Record<AiJobKind, TaskId[]> = {
  suggest_roles: ['suggest_roles'],
  voice_briefs: ['voice_briefs'],
  bible: ['chapter_notes', 'series_bible'],
  outline: ['outline'],
  scenes: ['scenes'],
  rewrite_scene: ['rewrite_scene'],
  sound_design: ['sound_design'],
}

export interface KeyStatus {
  source: 'slot' | 'stored' | 'none'
  slot?: string | null
  state: 'ok' | 'fehlt' | 'gesperrt' | 'ziel_geaendert' | 'keiner'
  required: boolean
}

export interface Profile {
  id: string
  name: string
  kind: ProviderKind
  kind_label: string
  base_url: string | null
  target: string | null
  target_allowed: boolean
  test_redirect: boolean
  locality: Locality
  default_model: string
  context_tokens: number
  options: Record<string, unknown>
  enabled: boolean
  revision: number
  key: KeyStatus
  usable: boolean
  unusable_reason: string | null
  legacy: boolean
  needs_target_confirmation: boolean
  last_check: { at: string | null; ok: boolean | null; message: string | null }
}

export interface KindInfo {
  kind: ProviderKind
  label: string
  cloud: boolean
  fixed_host: string | null
  needs_key: boolean
  optional_key: boolean
  base_url_editable: boolean
  model_download: boolean
  capabilities: {
    model_list: boolean
    structured_output: boolean
    json_mode: boolean
    temperature: boolean
    seed: boolean
    context_window_param: boolean
  }
  notes: string[]
}

export interface Effective {
  task: string
  label: string
  profile_id: string | null
  model: string | null
  origin: 'projekt' | 'aufgabe' | 'standard' | 'keine'
  model_origin: string
  fallback_enabled: boolean
  fallback_profile_id: string | null
  fallback_model: string | null
  locality: Locality | null
  kind: ProviderKind | null
  kind_label: string | null
  profile_name: string | null
  revision: number | null
  target: string | null
  usable: boolean
  blocked_reason: string | null
  blocked_remedy?: string | null
  overrides: Record<string, boolean>
}

export interface GlobalTask {
  task: string
  label: string
  level: number | null
  profile_id: string | null
  model: string | null
  fallback_enabled: boolean | null
  fallback_profile_id: string | null
  fallback_model: string | null
  effective: Effective | null
}

export interface Overview {
  mode: TextAIMode
  modes: { id: TextAIMode; label: string }[]
  profiles: Profile[]
  kinds: KindInfo[]
  allowed_targets: { host: string; port: number; locality: Locality; origin: string }[]
  key_entry: { allowed: boolean; reason: string | null }
  slots: { name: string; origin: string }[]
  tasks: GlobalTask[]
  templates: { id: string; label: string }[]
  data_scopes: { id: DataScope; label: string; level: number }[]
  categories: Record<string, string>
  test_mode: boolean
  test_cloud_redirect: boolean
}

export interface ModelInfo {
  id: string
  label: string
  context_tokens: number | null
  max_output_tokens: number | null
  structured_output: boolean | null
  installed: boolean | null
  remote: boolean
}

export interface CheckResult {
  ok: boolean
  message: string
  hint: string | null
  version?: string | null
  models_available?: boolean | null
  error_kind?: string | null
  note?: string
}

export interface SchemaTestInfo {
  target: string | null
  locality: Locality
  profile_name: string
  model: string
  data: string
  sample: string
  est_input_tokens: number
  max_output_tokens: number
  cost: { basis: 'lokal' | 'geschaetzt' | 'nicht_verfuegbar'; text: string; currency?: string; max?: string }
}

export interface SchemaTestResult extends SchemaTestInfo {
  ok: boolean
  message: string
  hint?: string | null
  error_kind?: string
  result: Record<string, unknown> | null
  usage: { input_tokens: number | null; output_tokens: number | null; reported: boolean } | null
}

export interface Affected {
  global_tasks: string[]
  projects: { id: string; title: string }[]
  active_jobs: string[]
}

export interface CostEstimate {
  basis: 'lokal' | 'geschaetzt' | 'nicht_verfuegbar'
  currency: string | null
  expected: string | null
  max: string | null
  price_source?: string
  price_as_of?: string
}

export interface PlanSubtask extends Effective {
  level: number
  categories: { id: string; label: string }[]
  description: string
  consent_required: boolean
  consent_valid: boolean
  fallback: { profile_id: string; revision: number; model: string; profile_name: string } | null
  context_tokens?: number
  legacy?: boolean
  source_fp?: string
  blocked_code?: string
  blocked_hint?: string | null
  estimate?: {
    requests: number
    input_tokens: number
    output_tokens: number
    preview: string | null
    rules: string[]
    sources: { ref: string; name: string }[]
    note: string | null
    max_requests?: number
    cost: CostEstimate
  }
}

export interface Plan {
  plan_id: string | null
  job_kind: AiJobKind
  params: Record<string, unknown>
  hash: string
  subtasks: PlanSubtask[]
  consent_required: boolean
  external: boolean
  usable: boolean
  expires_at?: string
}

export interface ConsentInfo {
  id: string
  task: string
  task_label: string
  scope: 'job' | 'task'
  profile_name: string
  model: string
  categories: string[]
  created_at: string | null
  revoked_at: string | null
  job_id: string | null
  valid_profile: boolean
}

export interface TaskRunSummary {
  task: string
  selected: { profile_name: string | null; kind: string | null; model: string | null; locality: Locality | null }
  used: { profile_name: string; kind: string; model: string; locality: Locality } | null
  fallback: { reason: string; from: string; to: string } | null
  finished_at?: string | null
}

export interface ProjectTask extends Effective {
  level: number
  project: { profile_id: string | null; model: string | null; fallback_enabled: boolean | null; fallback_profile_id: string | null; fallback_model: string | null }
  inherited: { profile_name: string | null; model: string | null; locality: Locality | null }
}

export interface ProjectTextAI {
  mode: TextAIMode
  policy: { data_scope: DataScope; budget_limit: string | null; budget_currency: string | null; budget_used: string | null }
  tasks: ProjectTask[]
  consents: ConsentInfo[]
  last_used: Record<string, TaskRunSummary>
  release_bible: ReleaseBible | null
  refs: Record<string, string>
}

export interface UsageEntry {
  id: string
  project_id: string | null
  project_hidden?: boolean
  job_id: string | null
  task: string
  profile_name: string
  provider_kind: string
  model: string
  locality: Locality
  status: 'reserved' | 'settled' | 'unclear' | 'failed' | 'released'
  currency: string | null
  reserved_amount: string | null
  cost_amount: string | null
  cost_basis: 'gemeldet' | 'geschaetzt' | 'unbekannt' | 'lokal' | null
  input_tokens: number | null
  output_tokens: number | null
  note: string | null
  created_at: string | null
}

export interface UsageGroup {
  project_id: string | null
  /** Privates Projekt eines anderen Kontos: Kosten sichtbar, Projekt anonym */
  project_hidden?: boolean
  task: string
  task_label: string
  profile_name: string
  model: string
  locality: Locality
  currency: string | null
  requests: number
  input_tokens: number
  output_tokens: number
  cost: string | null
  cost_unknown: number
  unclear: number
  estimated: number
}

export interface Price {
  id: string
  provider_kind: string
  model: string
  currency: string
  input_per_mtok: string
  output_per_mtok: string
  cached_input_per_mtok: string | null
  source: string
  as_of: string
  version: number
  active: boolean
}

export interface ProfileInput {
  name: string
  kind: ProviderKind
  base_url?: string | null
  default_model?: string
  context_tokens?: number
  options?: Record<string, unknown>
}

export interface TaskInput {
  profile_id?: string | null
  model?: string | null
  fallback_enabled?: boolean | null
  fallback_profile_id?: string | null
  fallback_model?: string | null
}

export interface TargetBrief {
  profile_name: string | null
  model: string | null
  locality: Locality | null
}

export interface ChangePreview {
  changes: { task: string; label: string; before: TargetBrief; after: TargetBrief }[]
  applied: boolean
  tasks?: GlobalTask[] | null
  warning?: string | null
  note?: string
  template?: string
  label?: string
}

export interface ReleaseBible {
  content: Record<string, unknown>
  edited: boolean
  stale: boolean
  needs_review: boolean
  basis_version: number | null
}

export const textaiApi = {
  overview: () => api.get<Overview>('/api/textai'),
  setMode: (mode: TextAIMode) => api.put<{ mode: TextAIMode }>('/api/textai/mode', { mode }),
  createProfile: (body: ProfileInput) => api.post<Profile>('/api/textai/profiles', body),
  updateProfile: (id: string, body: Partial<ProfileInput> & { enabled?: boolean }) =>
    api.patch<Profile>(`/api/textai/profiles/${enc(id)}`, body),
  affected: (id: string) => api.get<Affected>(`/api/textai/profiles/${enc(id)}/affected`),
  deleteProfile: (id: string) => api.delete<{ ok: boolean; affected: Affected }>(`/api/textai/profiles/${enc(id)}`),
  test: (id: string) => api.post<CheckResult>(`/api/textai/profiles/${enc(id)}/test`, {}),
  models: (id: string) => api.get<{ models: ModelInfo[]; hidden_remote?: number }>(`/api/textai/profiles/${enc(id)}/models`),
  schemaTestPreview: (id: string, model: string) =>
    api.post<SchemaTestInfo>(`/api/textai/profiles/${enc(id)}/schema-test/preview`, { model }),
  schemaTest: (id: string, model: string) =>
    api.post<SchemaTestResult>(`/api/textai/profiles/${enc(id)}/schema-test`, { model, confirm: true }),
  pull: (id: string, model: string) => api.post<Job>(`/api/textai/profiles/${enc(id)}/pull`, { model }),
  storeKey: (id: string, apiKey: string) =>
    api.put<{ ok: boolean; key: KeyStatus }>(`/api/textai/profiles/${enc(id)}/key`, { api_key: apiKey }),
  assignSlot: (id: string, slot: string) =>
    api.put<{ ok: boolean; key: KeyStatus }>(`/api/textai/profiles/${enc(id)}/key-slot`, { slot }),
  removeKey: (id: string) => api.delete<{ ok: boolean; key: KeyStatus }>(`/api/textai/profiles/${enc(id)}/key`),
  confirmTarget: (id: string, password: string) =>
    api.post<Profile>(`/api/textai/profiles/${enc(id)}/confirm-target`, { password }),

  putTask: (task: string, body: TaskInput) => api.put<{ tasks: GlobalTask[] }>(`/api/textai/tasks/${enc(task)}`, body),
  resetTasks: (task?: string) =>
    api.post<{ tasks: GlobalTask[] }>(`/api/textai/tasks/reset${task ? `?task=${enc(task)}` : ''}`, {}),
  applyAll: (profileId: string, model: string | null, apply: boolean) =>
    api.post<ChangePreview>('/api/textai/tasks/apply-all', { profile_id: profileId, model, apply }),
  template: (name: string, body: { profile_id?: string | null; model?: string | null; local_profile_id?: string | null; apply: boolean }) =>
    api.post<ChangePreview>(`/api/textai/templates/${enc(name)}`, body),

  project: (pid: string) => api.get<ProjectTextAI>(`/api/projects/${enc(pid)}/textai`),
  putProjectTask: (pid: string, task: string, body: TaskInput & { reset?: boolean }) =>
    api.put<Effective>(`/api/projects/${enc(pid)}/textai/tasks/${enc(task)}`, body),
  putPolicy: (
    pid: string,
    body: { data_scope?: DataScope; budget_limit?: string | null; budget_currency?: string | null; clear_budget?: boolean },
  ) =>
    api.put<{ data_scope: DataScope; budget_limit: string | null; budget_currency: string | null }>(
      `/api/projects/${enc(pid)}/textai/policy`,
      body,
    ),
  plan: (pid: string, jobKind: AiJobKind, params: Record<string, unknown>, store = true) =>
    api.post<Plan>(`/api/projects/${enc(pid)}/textai/plan${store ? '' : '?store_plan=false'}`, { job_kind: jobKind, params }),
  consent: (planId: string, scope: 'job' | 'task') =>
    api.post<{ plan_id: string; consents: ConsentInfo[] }>(`/api/textai/plans/${enc(planId)}/consent`, { scope }),
  revoke: (pid: string, consentId: string) =>
    api.post<{ revoked: number; note: string }>(`/api/projects/${enc(pid)}/textai/consents/${enc(consentId)}/revoke`, {}),
  revokeAll: (pid: string) => api.post<{ revoked: number }>(`/api/projects/${enc(pid)}/textai/consents/revoke-all`, {}),
  saveReleaseBible: (pid: string, content: Record<string, unknown>) =>
    api.put<{ release_bible: ReleaseBible | null }>(`/api/projects/${enc(pid)}/textai/release/bible`, { content }),
  resetReleaseBible: (pid: string) =>
    api.delete<{ derived: Record<string, unknown> | null; release_bible: ReleaseBible | null }>(
      `/api/projects/${enc(pid)}/textai/release/bible`,
    ),

  usage: (pid?: string) =>
    api.get<{ summary: UsageGroup[]; entries: UsageEntry[]; note: string }>(`/api/textai/usage${pid ? `?project_id=${enc(pid)}` : ''}`),
  resolveUsage: (id: string, decision: 'verbraucht' | 'nicht_verbraucht') =>
    api.post<UsageEntry>(`/api/textai/usage/${enc(id)}/resolve`, { decision }),
  prices: () => api.get<{ prices: Price[]; note: string }>('/api/textai/prices'),
  addPrice: (body: {
    provider_kind: string
    model: string
    currency: string
    input_per_mtok: string
    output_per_mtok: string
    cached_input_per_mtok?: string | null
    source: string
    as_of: string
  }) => api.post<Price>('/api/textai/prices', body),
  deactivatePrice: (id: string) => api.delete<{ ok: boolean }>(`/api/textai/prices/${enc(id)}`),
}

export const textaiKeys = {
  overview: ['textai'] as const,
  usage: (pid?: string) => ['textai', 'usage', pid ?? null] as const,
  prices: ['textai', 'prices'] as const,
  models: (profileId: string) => ['textai', 'models', profileId] as const,
  project: (pid: string) => ['p', pid, 'textai'] as const,
  estimate: (pid: string, kind: AiJobKind, params: Record<string, unknown>) => ['p', pid, 'textai-estimate', kind, params] as const,
}

// ------------------------------------------------------------------ Anzeigehilfen
export function localityLabel(l: Locality | null | undefined): string {
  return l === 'external' ? 'Extern' : l === 'local' ? 'Lokal' : 'Nicht zugeordnet'
}

/** „Lokal · Ollama · qwen3:4b“ bzw. „Extern · OpenAI · Modell“. */
export function targetLabel(e: { locality: Locality | null; kind_label?: string | null; profile_name?: string | null; model: string | null }): string {
  if (!e.locality) return 'Keine Text-KI zugeordnet'
  const who = e.profile_name || e.kind_label || ''
  return [localityLabel(e.locality), who, e.model || 'kein Modell'].filter(Boolean).join(' · ')
}

export function costLabel(c: CostEstimate | undefined | null): string {
  if (!c) return ''
  if (c.basis === 'lokal') return 'lokal, keine API-Gebühr'
  if (c.basis === 'nicht_verfuegbar') return 'Kosten unbekannt (kein Preis hinterlegt)'
  return `ca. ${c.expected} ${c.currency} (höchstens ${c.max} ${c.currency}, Schätzung)`
}

export const ORIGIN_LABEL: Record<string, string> = {
  projekt: 'Projekt',
  aufgabe: 'Aufgabenzuordnung',
  standard: 'Globaler Standard',
  keine: '–',
  verbindung: 'Standardmodell der Verbindung',
}

export const KEY_STATE_LABEL: Record<KeyStatus['state'], string> = {
  ok: 'Schlüssel verfügbar',
  fehlt: 'Schlüssel nicht verfügbar',
  gesperrt: 'Schlüssel gesperrt (Master-Schlüssel fehlt/falsch)',
  ziel_geaendert: 'Schlüssel gehört zu früherem Ziel',
  keiner: 'Kein Schlüssel',
}

export const REMEDY_LABEL: Record<string, string> = {
  schluessel_ersetzen: 'Schlüssel ersetzen',
  modell_wechseln: 'Modell wechseln',
  lokal_fortsetzen: 'Lokal fortsetzen',
  spaeter_erneut: 'Später erneut versuchen',
  verbrauch_klaeren: 'Verbrauch klären',
  budget_pruefen: 'Budget prüfen',
  freigabe_pruefen: 'Freigabe prüfen',
  datenumfang_pruefen: 'Datenumfang prüfen',
  verbindung_pruefen: 'Verbindung prüfen',
}
