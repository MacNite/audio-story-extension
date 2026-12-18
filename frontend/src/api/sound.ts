/**
 * Soundstudio (Hörspiel): Projekt-Einstellungen, Vertonungsplan, Geräuschregie, Zeitleiste,
 * Bibliothek und Einrichtung der Online-Anbieter.
 *
 * Der Browser erhält nie API-Schlüssel und nie direkte Anbieter-URLs: Vorschauen und Downloads
 * laufen ausschließlich über den Server, der Ziele, Lizenzen und Dateien prüft.
 */
import { api, postForm } from './client'
import type { Job } from './types'

const enc = encodeURIComponent

export type ProjectKind = 'audiobook' | 'radio_play'
export type SoundMode = 'local' | 'hybrid' | 'online'
export type ProviderId = 'local' | 'freesound' | 'openverse'
export type EventType = 'effect' | 'foley' | 'ambience' | 'transition' | 'music' | 'silence'
export type Anchor =
  | 'before_block'
  | 'block_start'
  | 'during_block'
  | 'after_block'
  | 'sentence_start'
  | 'sentence_end'
  | 'scene_start'
  | 'scene_end'
  | 'absolute'
export type EventState = 'open' | 'candidates' | 'assigned' | 'missing' | 'skipped' | 'discarded'
export type Occurrence = 'once' | 'recurring' | 'continuous'
export type Priority = 'required' | 'normal' | 'optional'
export type Reverb = 'none' | 'room' | 'hall' | 'outdoor'
export type Intensity = 'minimal' | 'balanced' | 'atmospheric' | 'cinematic'
export type Automation = 'manual' | 'assisted' | 'automatic'
export type PlanStatus = 'draft' | 'reviewed' | 'approved' | 'archived'
export type LibraryKind = 'effect' | 'foley' | 'ambience' | 'music'
export type PreviewTrack = 'mix' | 'erzaehler' | 'figuren' | 'geraeusche' | 'atmosphaere' | 'musik'

export interface SoundSettings {
  enabled: boolean
  use_sfx: boolean
  use_ambience: boolean
  use_music: boolean
  auto_plan: boolean
  auto_search: boolean
  auto_import: boolean
  require_confirmation: boolean
  intensity: Intensity
  automation: Automation
  min_confidence: number
  commercial_use: boolean
  allow_nc: boolean
  allow_by_sa: boolean
  online_consent_at: string | null
}

export interface OnlineInfo {
  allowed: boolean
  reason: string
  mode: SoundMode
  providers: { id: ProviderId; label: string }[]
  user_allowed: boolean
  offline: boolean
  transfer_notice: string
}

export interface LicenseInfo {
  code: string
  label: string
  attribution: boolean
  commercial: boolean
  modification: boolean
  share_alike: boolean
}

export interface EventAsset {
  id: string
  title: string
  provider: string
  quality: string
  duration_s: number | null
  license_code: string
  license_label: string
  author: string
  status: string
  replaced: boolean
}

export interface Candidate {
  provider: ProviderId
  item_id: string
  title: string
  author: string
  author_url: string
  source_url: string
  description: string
  license_code: string
  license_version: string
  license_url: string
  license_label: string
  tags: string[]
  category: string
  duration_s: number
  format: string
  filesize: number
  original_needs_oauth: boolean
  upstream_source: string
  rating: number | null
  downloads: number | null
  library_id: string | null
  score: number
  reasons: string[]
  license_ok: boolean
  license_reason: string
}

export interface SearchLogEntry {
  provider: string
  label?: string
  status?: string
  detail?: string
  count?: number
  at?: string
  used?: string | null
  fallback?: string | null
}

export interface SoundEvent {
  id: string
  plan_id: string
  project_id: string
  stable_id: string
  chapter_sid: string
  scene_id: string
  block_sid: string | null
  end_block_sid: string | null
  sentence_index: number | null
  text_ref: string
  position: number
  description: string
  query_en: string
  alt_queries: string[]
  event_type: EventType
  category: string
  occurrence: Occurrence
  rationale: string
  duration_ms: number | null
  anchor: Anchor
  offset_ms: number
  absolute_ms: number | null
  gain_db: number
  pan: number
  fade_in_ms: number
  fade_out_ms: number
  loop: boolean
  trim_start_ms: number
  trim_end_ms: number | null
  reverb: Reverb
  duck: boolean
  muted: boolean
  priority: Priority
  confidence: number
  state: EventState
  confirmed: boolean
  manual: boolean
  stale: boolean
  origin: 'ai' | 'manual' | 'legacy' | 'directions' | string
  library_asset_id: string | null
  candidates: Candidate[]
  search_log: SearchLogEntry[]
  created_at: string
  updated_at: string
  asset: EventAsset | null
}

export interface DroppedEntry {
  description?: string
  query_en?: string
  reason?: string
  block?: string
}

export interface PlanSummary {
  id: string
  project_id: string
  script_version_id: string
  number: number
  status: PlanStatus
  intensity: Intensity
  analysis: { scenes: number; dropped: Record<string, DroppedEntry[]>; method: string | null }
  created_at: string
  updated_at: string
  reviewed_at: string | null
  approved_at: string | null
  skip_unresolved: boolean
}

export interface PlanWithEvents extends PlanSummary {
  events: SoundEvent[]
  counts: Partial<Record<EventState, number>>
  stale: number
}

export interface BlockRef {
  sid: string
  role: string
  role_kind: string
  text: string
  direction: string
  pause_ms: number | null
  fp: string
}

export interface SceneOverview {
  key: string
  scene_id: string
  blocks: BlockRef[]
  analyzed: boolean
  events: number
}

export interface ChapterOverview {
  chapter_sid: string
  title: string
  scenes: SceneOverview[]
}

export interface PlanDetail extends PlanWithEvents {
  scenes: ChapterOverview[]
  version: { id: string; number: number; title: string; status: string }
  previews: Record<string, string>
  online: OnlineInfo
}

export interface SoundOverview {
  project_kind: ProjectKind
  settings: SoundSettings
  online: OnlineInfo
  version: { id: string; number: number; title: string } | null
  plan: PlanWithEvents | null
  older_plan: PlanSummary | null
  intensities: { id: Intensity; label: string }[]
  licenses: LicenseInfo[]
  test_mode: boolean
}

export interface Problem {
  event_id: string
  kind: 'stale' | 'required_missing' | 'unresolved' | 'file' | 'license' | 'unconfirmed'
  message: string
  priority?: Priority
}

export interface Problems {
  blocking: Problem[]
  unresolved: Problem[]
}

export interface TimelineBlockItem {
  kind: 'block'
  sid: string
  role: string
  text: string
  start: number
  end: number
}

export interface TimelineEventItem {
  kind: 'event'
  id: string
  stable_id: string
  description: string
  event_type: EventType
  state: EventState
  muted: boolean
  stale: boolean
  loop: boolean
  gain_db: number
  pan: number
  fade_in_ms: number
  fade_out_ms: number
  anchor: Anchor
  offset_ms: number
  has_asset: boolean
  asset_title: string | null
  start: number | null
  end: number | null
}

export type LaneId = 'narrator' | 'voices' | 'fx' | 'amb' | 'mus'

export interface Timeline {
  scene_key: string
  estimated: boolean
  duration: number
  lanes: {
    narrator: TimelineBlockItem[]
    voices: TimelineBlockItem[]
    fx: TimelineEventItem[]
    amb: TimelineEventItem[]
    mus: TimelineEventItem[]
  }
  preview: { key: string; tracks: Record<string, unknown>; created_at?: string } | null
}

export interface LibraryAsset {
  id: string
  provider: string
  provider_item_id: string
  quality: string
  upstream_source: string
  title: string
  description: string
  author: string
  author_url: string
  source_url: string
  license_code: string
  license_version: string
  license_url: string
  license_label: string
  license_confirmed: boolean
  attribution: string
  tags: string[]
  category: string
  kind: LibraryKind
  loopable: boolean
  duration_s: number | null
  sample_rate: number | null
  channels: number | null
  format: string
  size_bytes: number
  sha256: string
  status: string
  visibility: 'private' | 'shared'
  owner_id: string | null
  edit_notes: string
  imported_at: string
  can_edit: boolean
  usage?: { project_id: string | null; project_title: string; plan_number: number | null; events: number }[]
}

export interface LibraryPage {
  items: LibraryAsset[]
  total: number
  page: number
  page_size: number
}

export interface LibraryStats {
  bytes: number
  count: number
  limit_bytes: number
}

export interface SoundConfig {
  mode: SoundMode
  modes: { id: SoundMode; label: string }[]
  offline: boolean
  test_mode: boolean
  user_allowed: boolean
  freesound: {
    enabled: boolean
    oauth_client_id: string
    key_source: SecretSource
    client_secret_source: SecretSource
    oauth_connected: boolean
    oauth_expires_at: number | null
    cooling_s: number
    note: string
  }
  openverse: {
    enabled: boolean
    client_source: SecretSource
    cooling_s: number
    note: string
  }
  limits: { max_download_bytes: number; max_duration_s: number; library_max_bytes: number; cache_hours: number }
  transfer_notice: string
}

/** Herkunft eines Schlüssels – nie der Wert. */
export type SecretSource = 'datei' | 'umgebung' | 'verschluesselt' | 'gesperrt' | null

export interface ProviderTest {
  ok: boolean
  message?: string
  hint?: string | null
  kind?: string
  [k: string]: unknown
}

export interface SearchResult {
  candidates: Candidate[]
  log: SearchLogEntry[]
  used_provider: string | null
  fallback_reason: string | null
  online: OnlineInfo
}

export type EventFields = Partial<
  Pick<
    SoundEvent,
    | 'description'
    | 'query_en'
    | 'alt_queries'
    | 'event_type'
    | 'category'
    | 'occurrence'
    | 'block_sid'
    | 'end_block_sid'
    | 'sentence_index'
    | 'anchor'
    | 'offset_ms'
    | 'absolute_ms'
    | 'duration_ms'
    | 'gain_db'
    | 'pan'
    | 'fade_in_ms'
    | 'fade_out_ms'
    | 'loop'
    | 'trim_start_ms'
    | 'trim_end_ms'
    | 'reverb'
    | 'duck'
    | 'muted'
    | 'priority'
  >
>

export interface EventPatch extends EventFields {
  confirmed?: boolean
  state?: 'open' | 'skipped' | 'discarded'
  clear_end_block?: boolean
  clear_duration?: boolean
  clear_trim_end?: boolean
}

export type BulkAction = 'confirm' | 'unconfirm' | 'skip' | 'discard' | 'restore' | 'mute' | 'unmute' | 'accept_best'

export interface AnalyzeBody {
  version_id: string
  method: 'ai' | 'directions'
  only_missing: boolean
  scene_keys?: string[]
}

/** Parameter der Übertragungsvorschau – identisch zu den Serverparametern des Auftrags. */
export function designParams(body: AnalyzeBody): Record<string, unknown> {
  const p: Record<string, unknown> = { version_id: body.version_id, only_missing: body.only_missing }
  if (body.scene_keys?.length) p.scene_keys = body.scene_keys
  return p
}

export interface UploadMeta {
  title: string
  license_code: string
  license_version?: string
  author?: string
  source_url?: string
  kind?: LibraryKind
  loopable?: boolean
  tags?: string
  visibility?: 'private' | 'shared'
  rights_confirmed: boolean
}

const planQuery = (planId?: string | null) => (planId ? `?plan_id=${enc(planId)}` : '')

export const soundApi = {
  // Projekt
  overview: (pid: string) => api.get<SoundOverview>(`/api/projects/${enc(pid)}/sound`),
  saveSettings: (pid: string, body: Partial<Omit<SoundSettings, 'online_consent_at'>>) =>
    api.put<SoundSettings>(`/api/projects/${enc(pid)}/sound/settings`, body),
  grantOnline: (pid: string) => api.post<OnlineInfo>(`/api/projects/${enc(pid)}/sound/online-consent`, { confirm: true }),
  revokeOnline: (pid: string) => api.delete<OnlineInfo>(`/api/projects/${enc(pid)}/sound/online-consent`),
  ensurePlan: (pid: string, versionId?: string) =>
    api.post<PlanSummary>(`/api/projects/${enc(pid)}/sound/plan`, versionId ? { version_id: versionId } : {}),
  analyze: (pid: string, body: AnalyzeBody, planId?: string | null) =>
    api.post<Job>(`/api/projects/${enc(pid)}/sound/analyze${planQuery(planId)}`, body),
  autopilot: (pid: string, body: AnalyzeBody, planId?: string | null) =>
    api.post<{ stage: 'analyze' | 'search'; job: Job }>(`/api/projects/${enc(pid)}/sound/autopilot${planQuery(planId)}`, body),

  // Plan
  plan: (planId: string) => api.get<PlanDetail>(`/api/sound/plans/${enc(planId)}`),
  problems: (planId: string) => api.get<Problems>(`/api/sound/plans/${enc(planId)}/problems`),
  searchPlan: (planId: string, body: { event_ids?: string[]; online?: boolean; accept?: boolean }) =>
    api.post<Job>(`/api/sound/plans/${enc(planId)}/search`, body),
  createEvent: (planId: string, body: EventFields & { chapter_sid?: string; scene_id?: string }) =>
    api.post<SoundEvent>(`/api/sound/plans/${enc(planId)}/events`, body),
  bulk: (planId: string, eventIds: string[], action: BulkAction) =>
    api.post<{ changed: number; errors: string[]; job: Job | null }>(`/api/sound/plans/${enc(planId)}/bulk`, {
      event_ids: eventIds,
      action,
    }),
  review: (planId: string) => api.post<PlanSummary>(`/api/sound/plans/${enc(planId)}/review`, {}),
  approve: (planId: string, skipUnresolved = false) =>
    api.post<PlanSummary & { result: Record<string, unknown> }>(`/api/sound/plans/${enc(planId)}/approve`, {
      skip_unresolved: skipUnresolved,
    }),
  reopen: (planId: string) => api.post<PlanSummary>(`/api/sound/plans/${enc(planId)}/reopen`, {}),
  timeline: (planId: string, sceneKey: string) =>
    api.get<Timeline>(`/api/sound/plans/${enc(planId)}/timeline?scene_key=${enc(sceneKey)}`),
  preview: (planId: string, sceneKey: string) =>
    api.post<Job>(`/api/sound/plans/${enc(planId)}/preview`, { scene_key: sceneKey }),
  previewUrl: (planId: string, key: string, track: PreviewTrack) =>
    `/api/sound/plans/${enc(planId)}/preview/${enc(key)}/${enc(track)}`,

  // Ereignisse
  patchEvent: (eventId: string, body: EventPatch) => api.patch<SoundEvent>(`/api/sound/events/${enc(eventId)}`, body),
  deleteEvent: (eventId: string) =>
    api.delete<{ deleted: boolean; discarded: boolean }>(`/api/sound/events/${enc(eventId)}`),
  assign: (eventId: string, body: { asset_id?: string; provider?: ProviderId; item_id?: string }) =>
    api.post<{ event: SoundEvent; job: Job | null }>(`/api/sound/events/${enc(eventId)}/assign`, body),
  unassign: (eventId: string) => api.post<SoundEvent>(`/api/sound/events/${enc(eventId)}/unassign`, {}),

  // Suche
  search: (body: {
    project_id: string
    query_en: string
    alternatives?: string[]
    event_type?: EventType
    duration_s?: number | null
    online?: boolean
    providers?: ProviderId[]
    event_id?: string
  }) => api.post<SearchResult>('/api/sound/search', body),
  /** Vorschau eines Online-Treffers – läuft über den Server (nie direkt zum Anbieter). */
  onlinePreviewUrl: (provider: ProviderId, itemId: string, projectId: string) =>
    `/api/sound/preview/${enc(provider)}/${enc(itemId)}?project_id=${enc(projectId)}`,
  importOnline: (body: { project_id: string; provider: ProviderId; item_id: string; event_id?: string }) =>
    api.post<Job>('/api/sound/import', body),

  // Bibliothek
  library: (q: { q?: string; kind?: string; license?: string; provider?: string; status?: string; mine?: boolean; page?: number }) => {
    const s = new URLSearchParams()
    for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== '' && v !== false) s.set(k, String(v))
    return api.get<LibraryPage>(`/api/sound/library?${s.toString()}`)
  },
  libraryStats: () => api.get<LibraryStats>('/api/sound/library-stats'),
  asset: (id: string) => api.get<LibraryAsset>(`/api/sound/library/${enc(id)}`),
  assetAudioUrl: (id: string) => `/api/sound/library/${enc(id)}/audio`,
  patchAsset: (
    id: string,
    body: Partial<
      Pick<
        LibraryAsset,
        | 'title'
        | 'description'
        | 'author'
        | 'source_url'
        | 'license_code'
        | 'license_version'
        | 'kind'
        | 'loopable'
        | 'category'
        | 'visibility'
        | 'edit_notes'
      >
    > & { tags?: string[]; confirm_license?: boolean },
  ) => api.patch<LibraryAsset>(`/api/sound/library/${enc(id)}`, body),
  deleteAsset: (id: string) => api.delete<{ deleted: boolean }>(`/api/sound/library/${enc(id)}`),
  verifyAsset: (id: string) => api.post<LibraryAsset>(`/api/sound/library/${enc(id)}/verify`, {}),
  cleanup: () => api.post<Record<string, number>>('/api/sound/library/cleanup', {}),
  upload: (file: File, meta: UploadMeta) => {
    const fd = new FormData()
    fd.append('file', file)
    for (const [k, v] of Object.entries(meta)) if (v !== undefined) fd.append(k, typeof v === 'boolean' ? String(v) : v)
    return postForm<LibraryAsset>('/api/sound/library/upload', fd)
  },

  // Einrichtung (Administration)
  config: () => api.get<SoundConfig>('/api/sound/config'),
  saveConfig: (body: { mode?: SoundMode; freesound?: { enabled?: boolean; oauth_client_id?: string }; openverse?: { enabled?: boolean } }) =>
    api.put<SoundConfig>('/api/sound/config', body),
  saveSecret: (
    name: 'freesound' | 'freesound_client_secret' | 'openverse_client',
    body: { value?: string; client_id?: string; client_secret?: string },
  ) => api.put<SoundConfig>(`/api/sound/secrets/${enc(name)}`, body),
  deleteSecret: (name: 'freesound' | 'freesound_client_secret' | 'openverse_client' | 'freesound_oauth') =>
    api.delete<SoundConfig>(`/api/sound/secrets/${enc(name)}`),
  testProvider: (name: 'freesound' | 'openverse') => api.post<ProviderTest>(`/api/sound/providers/${enc(name)}/test`, {}),
  oauthStart: () => api.post<{ authorize_url: string; state: string; expires_in: number }>('/api/sound/freesound/oauth/start', {}),
  oauthFinish: (code: string, state: string) => api.post<SoundConfig>('/api/sound/freesound/oauth/finish', { code, state }),
}

/** Query-Schlüssel: Projektbezogenes unter ['p', pid] (Live-Ereignisse laden es neu). */
export const soundKeys = {
  overview: (pid: string) => ['p', pid, 'sound'] as const,
  plan: (pid: string, planId: string) => ['p', pid, 'sound', 'plan', planId] as const,
  problems: (pid: string, planId: string) => ['p', pid, 'sound', 'problems', planId] as const,
  timeline: (pid: string, planId: string, scene: string) => ['p', pid, 'sound', 'timeline', planId, scene] as const,
  library: (q: Record<string, unknown>) => ['sound-library', q] as const,
  libraryAll: ['sound-library'] as const,
  libraryStats: ['sound-library-stats'] as const,
  config: ['sound-config'] as const,
}
