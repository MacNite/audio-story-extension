import { api, postForm, request } from './client'
import type {
  ReferenceDeleteResult,
  Asset,
  Bible,
  BibleContent,
  ExternalExportBody,
  ExternalImportBody,
  ExternalImportResult,
  ExternalPackage,
  ExternalTaskInfo,
  BoundaryCheck,
  CastingDesignResult,
  CastingOverview,
  Clip,
  Consent,
  DiffEntry,
  Job,
  Me,
  Peaks,
  Project,
  ProjectKind,
  ProjectVisibility,
  UserAccount,
  ProductionDetail,
  ProductionPlan,
  ProductionSummary,
  PublicStatus,
  RegionPeaks,
  Role,
  ScriptBlock,
  ScriptChapter,
  ScriptList,
  ScriptVersionDetail,
  ScriptVersionSummary,
  Segment,
  SetupOverview,
  Source,
  SourceList,
  DiarizeOptions,
  DiarizePreview,
  ReviewItem,
  SpeakerComparison,
  SpeakerOverview,
  SpeakerTimelineData,
  SpeakerMode,
  TimedWord,
  EditorOverview,
  AssignRequest,
  AssignResult,
  StepInfo,
  SystemStatus,
  TemplateSettings,
  Transcript,
  TtsEngine,
  UploadInfo,
  Voice,
  VoiceList,
  VoiceVersion,
  OllamaHealth,
  SfxRef,
  MusicRef,
  Outline,
} from './types'

const enc = encodeURIComponent

/** Plan-ID der bestätigten Übertragungsvorschau (bindet die Freigabe an den geprüften Auftragsplan). */
const planQuery = (planId?: string | null) => (planId ? `?plan_id=${enc(planId)}` : '')

// ------------------------------------------------------------------ Anmeldung & System
export const authApi = {
  me: () => api.get<Me>('/api/auth/me', { skipAuthRedirect: true }),
  login: (username: string, password: string) =>
    api.post<Me>('/api/auth/login', { username, password }, { skipAuthRedirect: true }),
  logout: () => api.post<{ ok: boolean }>('/api/auth/logout', {}, { skipAuthRedirect: true }),
  changePassword: (current: string, next: string) =>
    api.post<{ ok: boolean; csrf_token: string; other_sessions_ended?: boolean }>('/api/auth/password', { current, new: next }),
}

export const systemApi = {
  publicStatus: () => api.get<PublicStatus>('/api/public-status', { skipAuthRedirect: true }),
  status: () => api.get<SystemStatus>('/api/system/status'),
  setup: () => api.get<SetupOverview>('/api/setup'),
  downloadModels: (keys: string[], piperVoice?: string | null) =>
    api.post<Job[]>('/api/setup/models/download', { keys, piper_voice: piperVoice ?? null }),
  testOllama: (body: { url?: string; model?: string }) => api.post<OllamaHealth>('/api/setup/ollama/test', body),
  saveOllama: (body: { url?: string; model?: string; num_ctx?: number }) =>
    api.put<Record<string, unknown>>('/api/setup/ollama', body),
  pullOllama: (model?: string) => api.post<Job>('/api/setup/ollama/pull', model ? { model } : {}),
  ttsEngines: () => api.get<TtsEngine[]>('/api/tts/engines'),
}

// ------------------------------------------------------------------ Benutzerverwaltung (Administration)
export interface UserCreate {
  username: string
  password: string
  is_admin?: boolean
  allow_external_ai?: boolean
  allow_online_sound?: boolean
  must_change_password?: boolean
}

export const userApi = {
  list: () => api.get<UserAccount[]>('/api/users'),
  create: (body: UserCreate) => api.post<UserAccount>('/api/users', body),
  patch: (
    id: string,
    body: Partial<Pick<UserAccount, 'username' | 'is_admin' | 'disabled' | 'allow_external_ai' | 'allow_online_sound'>>,
  ) =>
    api.patch<UserAccount>(`/api/users/${enc(id)}`, body),
  resetPassword: (id: string, password: string, mustChange = true) =>
    api.post<UserAccount>(`/api/users/${enc(id)}/password`, { password, must_change_password: mustChange }),
  remove: (id: string, transferTo?: string | null) =>
    api.delete<{ deleted: boolean; projects_transferred: number; transferred_to: string | null }>(
      `/api/users/${enc(id)}${transferTo ? `?transfer_to=${enc(transferTo)}` : ''}`,
    ),
}

// ------------------------------------------------------------------ Projekte
/** Soundstudio-Optionen beim Anlegen (Online-Zugriffe bleiben trotzdem bis zur Freigabe gesperrt). */
export interface ProjectSoundOptions {
  enabled?: boolean
  use_sfx?: boolean
  use_ambience?: boolean
  use_music?: boolean
  auto_plan?: boolean
  auto_search?: boolean
  auto_import?: boolean
}

export const projectApi = {
  list: () => api.get<Project[]>('/api/projects'),
  get: (id: string) => api.get<Project>(`/api/projects/${enc(id)}`),
  steps: (id: string) => api.get<StepInfo[]>(`/api/projects/${enc(id)}/steps`),
  create: (
    title: string,
    description = '',
    visibility: ProjectVisibility = 'private',
    kind: ProjectKind = 'audiobook',
    sound?: ProjectSoundOptions,
  ) => api.post<Project>('/api/projects', { title, description, visibility, kind, ...(sound ? { sound } : {}) }),
  patch: (
    id: string,
    body: Partial<Pick<Project, 'title' | 'description' | 'last_step' | 'visibility' | 'kind' | 'source_mode' | 'existing_roles_only'>> & {
      meta?: Record<string, string>
    },
  ) =>
    api.patch<Project>(`/api/projects/${enc(id)}`, body),
  remove: (id: string) => api.delete<{ deleted: boolean; bytes_freed: number }>(`/api/projects/${enc(id)}`),
  uploadCover: (id: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return postForm<Project>(`/api/projects/${enc(id)}/cover`, fd)
  },
}

// ------------------------------------------------------------------ Aufträge
export const jobApi = {
  list: (projectId: string | null, opts: { active?: boolean; limit?: number } = {}) => {
    const q = new URLSearchParams()
    if (projectId) q.set('project_id', projectId)
    if (opts.active) q.set('active', 'true')
    if (opts.limit) q.set('limit', String(opts.limit))
    return api.get<Job[]>(`/api/jobs?${q.toString()}`)
  },
  get: (id: string) => api.get<Job>(`/api/jobs/${enc(id)}`),
  /** Ändert sich der Wert, wurde am Projekt etwas geändert (Ersatz für Live-Ereignisse) */
  changes: (projectId: string) => api.get<{ revision: string }>(`/api/projects/${enc(projectId)}/changes`),
  control: (id: string, action: 'pause' | 'resume' | 'cancel') =>
    api.post<Job>(`/api/jobs/${enc(id)}/control`, { action }),
  retry: (id: string, planId?: string | null) =>
    api.post<Job>(`/api/jobs/${enc(id)}/retry`, planId ? { plan_id: planId } : {}),
}

// ------------------------------------------------------------------ Schritt 1
export const sourceApi = {
  list: (pid: string) => api.get<SourceList>(`/api/projects/${enc(pid)}/sources`),
  openUploads: (pid: string) => api.get<UploadInfo[]>(`/api/projects/${enc(pid)}/uploads`),
  createUpload: (pid: string, filename: string, size: number) =>
    api.post<UploadInfo>(`/api/projects/${enc(pid)}/uploads`, { filename, size }),
  getUpload: (id: string) => api.get<UploadInfo>(`/api/uploads/${enc(id)}`),
  abortUpload: (id: string) => api.delete<{ ok: boolean }>(`/api/uploads/${enc(id)}`),
  completeUpload: (id: string) => api.post<Source>(`/api/uploads/${enc(id)}/complete`, {}),
  patch: (id: string, body: { display_name?: string; use_text?: boolean; use_voice?: boolean }) =>
    api.patch<Source>(`/api/sources/${enc(id)}`, body),
  order: (pid: string, ids: string[]) => api.post<{ ok: boolean }>(`/api/projects/${enc(pid)}/sources/order`, { ids }),
  rights: (id: string, confirmed: boolean, statement: string) =>
    api.post<Source>(`/api/sources/${enc(id)}/rights`, { confirmed, statement }),
  remove: (id: string) => api.delete<{ ok: boolean }>(`/api/sources/${enc(id)}`),
  reanalyze: (id: string) => api.post<Job>(`/api/sources/${enc(id)}/reanalyze`, {}),
  peaks: (id: string) => api.get<Peaks>(`/api/sources/${enc(id)}/peaks`),
  regionPeaks: (id: string, start: number, end: number, points = 800) =>
    api.get<RegionPeaks>(
      `/api/sources/${enc(id)}/region-peaks?start=${start.toFixed(3)}&end=${end.toFixed(3)}&points=${points}`,
    ),
  transcribe: (pid: string, body: { source_ids?: string[]; force?: boolean } = {}) =>
    api.post<Job[]>(`/api/projects/${enc(pid)}/transcribe`, body),
}

// ------------------------------------------------------------------ Schritt 2
export const transcriptApi = {
  get: (sourceId: string, chapter?: number | null) =>
    api.get<Transcript>(
      `/api/sources/${enc(sourceId)}/transcript${chapter != null ? `?chapter=${chapter}` : ''}`,
    ),
  search: (pid: string, q: string) => api.get<Segment[]>(`/api/projects/${enc(pid)}/search?q=${enc(q)}`),
  patchSegment: (id: string, body: { text?: string; speaker_id?: string; role_id?: string; clear_role?: boolean }) =>
    api.patch<Segment>(`/api/segments/${enc(id)}`, body),
  split: (id: string, charOffset: number) =>
    api.post<Segment[]>(`/api/segments/${enc(id)}/split`, { char_offset: charOffset }),
  mergeNext: (id: string) => api.post<Segment>(`/api/segments/${enc(id)}/merge-next`, {}),
  undo: (sourceId: string) => api.post<{ undone: string }>(`/api/sources/${enc(sourceId)}/transcript/undo`, {}),
  approve: (sourceId: string) =>
    api.post<{ ok: boolean; status: string }>(`/api/sources/${enc(sourceId)}/transcript/approve`, {}),
  reopen: (sourceId: string) =>
    api.post<{ ok: boolean; status: string }>(`/api/sources/${enc(sourceId)}/transcript/reopen`, {}),
  exportUrl: (sourceId: string, format: 'txt' | 'srt' | 'json') =>
    `/api/sources/${enc(sourceId)}/transcript/export?format=${format}`,
  boundaryCheck: (sourceId: string) => api.get<BoundaryCheck>(`/api/sources/${enc(sourceId)}/transcript/boundary-check`),
  bulkAssign: (body: { segment_ids: string[]; role_id?: string | null; speaker_id?: string | null }) =>
    api.post<{ updated: number }>('/api/segments/bulk-assign', body),
}

// ------------------------------------------------------------------ Schritt 3
export const speakerApi = {
  diarize: (pid: string, force = false, options: DiarizeOptions = {}) =>
    api.post<Job>(`/api/projects/${enc(pid)}/diarize${force ? '?force=true' : ''}`, options),
  diarizePreview: (pid: string, sourceIds?: string[]) =>
    api.post<DiarizePreview>(`/api/projects/${enc(pid)}/diarize/preview`, sourceIds ? { source_ids: sourceIds } : {}),
  review: (pid: string) => api.get<{ items: ReviewItem[]; reliable: number }>(`/api/projects/${enc(pid)}/speakers/review`),
  timeline: (sourceId: string) => api.get<SpeakerTimelineData>(`/api/sources/${enc(sourceId)}/speaker-timeline`),
  /** Volle Texte, Rollen und Textzustand für den Editor. */
  timelineDetail: (sourceId: string) => api.get<SpeakerTimelineData>(`/api/sources/${enc(sourceId)}/speaker-timeline?detail=true`),
  words: (sourceId: string, start: number, end: number) =>
    api.get<{ source_id: string; words: Record<string, TimedWord[]> }>(
      `/api/sources/${enc(sourceId)}/speaker-timeline/words?start=${start.toFixed(3)}&end=${end.toFixed(3)}`,
    ),
  editor: (pid: string) => api.get<EditorOverview>(`/api/projects/${enc(pid)}/speaker-editor`),
  assign: (pid: string, body: AssignRequest) => api.post<AssignResult>(`/api/projects/${enc(pid)}/speaker-editor/assign`, body),
  setMode: (pid: string, mode: SpeakerMode) =>
    api.put<{ mode: SpeakerMode; mode_chosen: boolean }>(`/api/projects/${enc(pid)}/speaker-editor/mode`, { mode }),
  undo: (pid: string, operationId?: string) =>
    api.post<{ undone: string; job: Job | null }>(`/api/projects/${enc(pid)}/speakers/undo`, operationId ? { operation_id: operationId } : {}),
  /** Fehlende Stimmabdrücke berechnen, ohne Zuordnungen zu ändern. */
  refresh: (pid: string) => api.post<Job>(`/api/projects/${enc(pid)}/speakers/refresh`, {}),
  acceptReliable: (pid: string) =>
    api.post<{ merged: number; skipped: number }>(`/api/projects/${enc(pid)}/speaker-matches/accept-reliable`, {}),
  compare: (a: string, b: string) => api.post<SpeakerComparison>('/api/speakers/compare', { a, b }),
  different: (a: string, b: string) => api.post<{ ok: boolean }>('/api/speakers/different', { a, b }),
  suggestSplit: (id: string) => api.post<Job>(`/api/speakers/${enc(id)}/split/suggest`, {}),
  makeDialogue: (sourceId: string) => api.post<Job>(`/api/sources/${enc(sourceId)}/dialogue`, {}),
  deleteDialogue: (sourceId: string) => api.delete<{ ok: boolean }>(`/api/sources/${enc(sourceId)}/dialogue`),
  overview: (pid: string) => api.get<SpeakerOverview>(`/api/projects/${enc(pid)}/speakers`),
  segments: (speakerId: string, limit = 500) =>
    api.get<Segment[]>(`/api/speakers/${enc(speakerId)}/segments?limit=${limit}`),
  patch: (id: string, body: { name?: string; color?: string; verified?: boolean; aliases?: string[] }) =>
    api.patch<{ ok: boolean }>(`/api/speakers/${enc(id)}`, body),
  merge: (targetId: string, otherIds: string[], override = false) =>
    api.post<{ ok: boolean }>('/api/speakers/merge', { target_id: targetId, other_ids: otherIds, override }),
  split: (id: string, segmentIds: string[], name?: string) =>
    api.post<{ id: string; name: string }>(`/api/speakers/${enc(id)}/split`, { segment_ids: segmentIds, name: name ?? null }),
  suggestClips: (id: string) => api.post<Clip[]>(`/api/speakers/${enc(id)}/clips/suggest`, {}),
  addClip: (id: string, body: { source_id: string; start: number; end: number; ref_text?: string }) =>
    api.post<Clip>(`/api/speakers/${enc(id)}/clips`, body),
  patchClip: (id: string, body: { start?: number; end?: number; ref_text?: string; favorite?: boolean }) =>
    api.patch<Clip>(`/api/clips/${enc(id)}`, body),
  deleteClip: (id: string) => api.delete<{ ok: boolean }>(`/api/clips/${enc(id)}`),
  decideMatch: (id: string, decision: 'accept' | 'reject' | 'unsure' | 'later' | 'pending') =>
    api.post<{ ok: boolean; status: string }>(`/api/speaker-matches/${enc(id)}/${decision}`, {}),
  createRole: (pid: string, body: { name: string; kind?: 'character' | 'narrator'; description?: string; speaker_ids?: string[] }) =>
    api.post<Role>(`/api/projects/${enc(pid)}/roles`, body),
  patchRole: (
    id: string,
    body: Partial<{
      name: string
      kind: 'character' | 'narrator'
      description: string
      speaker_ids: string[]
      confirmed: boolean
      color: string
      voice_id: string | null
      /** Verknüpfung mit einer Bibel-Figur; leer löst sie. */
      bible_name: string
      voice_instruct: string
      voice_sample: string
    }>,
  ) => api.patch<Role>(`/api/roles/${enc(id)}`, body),
  deleteRole: (id: string) => api.delete<{ ok: boolean }>(`/api/roles/${enc(id)}`),
  decideProposal: (roleId: string, speakerId: string, decision: 'accept' | 'reject') =>
    api.post<Role>(`/api/roles/${enc(roleId)}/proposals/${enc(speakerId)}/${decision}`, {}),
  suggestRoles: (pid: string, planId?: string | null) =>
    api.post<Job>(`/api/projects/${enc(pid)}/roles/suggest${planQuery(planId)}`, {}),
  confirm: (pid: string, acknowledgeOpen = false) =>
    api.post<{ ok: boolean }>(`/api/projects/${enc(pid)}/speakers/confirm`, { acknowledge_open: acknowledgeOpen }),
}

// ------------------------------------------------------------------ Schritt 4
/** Besetzungsabgleich: Personen der Geschichte ohne Rolle oder Stimme finden und besetzen. */
export const castingApi = {
  overview: (pid: string) => api.get<CastingOverview>(`/api/projects/${enc(pid)}/casting`),
  rolesFromBible: (pid: string, names: string[], withBriefs = true) =>
    api.post<CastingOverview & { created: Role[] }>(`/api/projects/${enc(pid)}/casting/roles`, {
      names,
      with_briefs: withBriefs,
    }),
  ignore: (pid: string, name: string, ignored: boolean) =>
    api.post<CastingOverview>(`/api/projects/${enc(pid)}/casting/ignore`, { name, ignored }),
  /** Regelbasierte Vorgaben antworten sofort; mit der Text-KI entsteht ein Auftrag (Freigabe über planId). */
  briefs: (pid: string, body: { role_ids: string[]; method: 'rules' | 'ai'; overwrite?: boolean }, planId?: string) =>
    api.post<Partial<CastingOverview> & { updated: number; job: Job | null }>(
      `/api/projects/${enc(pid)}/casting/briefs${planId ? `?plan_id=${enc(planId)}` : ''}`,
      body,
    ),
  designVoices: (pid: string, roleIds: string[], count = 2) =>
    api.post<CastingDesignResult>(`/api/projects/${enc(pid)}/casting/voices`, { role_ids: roleIds, count }),
}

export const voiceApi = {
  list: (pid: string) => api.get<VoiceList>(`/api/projects/${enc(pid)}/voices`),
  create: (pid: string, body: { name: string; kind: 'design' | 'standard' | 'reference'; role_id?: string | null }) =>
    api.post<Voice>(`/api/projects/${enc(pid)}/voices`, body),
  patch: (id: string, name: string) => api.patch<Voice>(`/api/voices/${enc(id)}`, { name }),
  remove: (id: string) => api.delete<{ ok: boolean } & ReferenceDeleteResult>(`/api/voices/${enc(id)}`),
  design: (id: string, body: { instruct: string; text: string; count: number; params?: Record<string, number> }) =>
    api.post<Job>(`/api/voices/${enc(id)}/design`, body),
  selectCandidate: (voiceId: string, candidateId: string) =>
    api.post<{ voice: Voice; version_id: string }>(`/api/voices/${enc(voiceId)}/candidates/${enc(candidateId)}/select`, {}),
  consent: (id: string, body: { statement: string; scope: string; speaker_id?: string | null; source_ids?: string[] }) =>
    api.post<Consent>(`/api/voices/${enc(id)}/consent`, body),
  revoke: (id: string) => api.post<{ revoked: number; voice: Voice }>(`/api/voices/${enc(id)}/consent/revoke`, {}),
  deleteReference: (id: string) =>
    api.post<ReferenceDeleteResult>(`/api/voices/${enc(id)}/reference/delete`, {}),
  createVersion: (
    id: string,
    body: { clip_id?: string; standard_voice?: string; ref_text?: string; params?: Record<string, number>; from_version_id?: string },
  ) => api.post<{ voice: Voice; version_id: string }>(`/api/voices/${enc(id)}/versions`, body),
  patchVersion: (id: string, body: { params?: Record<string, number>; ref_text?: string }) =>
    api.patch<VoiceVersion>(`/api/voice-versions/${enc(id)}`, body),
  confirmVersion: (id: string) => api.post<Voice>(`/api/voice-versions/${enc(id)}/confirm`, {}),
  test: (versionId: string, text: string) => api.post<Job>(`/api/voice-versions/${enc(versionId)}/test`, { text }),
  adopt: (pid: string) => api.post<{ ok: boolean }>(`/api/projects/${enc(pid)}/voices/adopt`, {}),
  storage: (id: string) => api.get<{ bytes: number }>(`/api/voices/${enc(id)}/storage`),
}

// ------------------------------------------------------------------ Schritt 5
export interface BlockPatch {
  role_id?: string
  voice_id?: string
  clear_voice?: boolean
  text?: string
  direction?: string
  pause_ms?: number
  sfx?: SfxRef[]
  music?: MusicRef | null
  clear_music?: boolean
}

export const scriptApi = {
  bible: (pid: string) => api.get<Bible>(`/api/projects/${enc(pid)}/bible`),
  saveBible: (pid: string, content: BibleContent) =>
    api.put<{ ok: boolean; version: number }>(`/api/projects/${enc(pid)}/bible`, { content }),
  generateBible: (pid: string, force = false, planId?: string | null) => {
    const q = new URLSearchParams()
    if (force) q.set('force', 'true')
    if (planId) q.set('plan_id', planId)
    const qs = q.toString()
    return api.post<Job>(`/api/projects/${enc(pid)}/bible/generate${qs ? `?${qs}` : ''}`, {})
  },
  list: (pid: string) => api.get<ScriptList>(`/api/projects/${enc(pid)}/script`),
  create: (pid: string, body: { mode: 'template' | 'import' | 'transcript'; title?: string; settings?: TemplateSettings; text?: string; unclear_to_narrator?: boolean }) =>
    api.post<ScriptVersionDetail>(`/api/projects/${enc(pid)}/script/versions`, body),
  get: (vid: string) => api.get<ScriptVersionDetail>(`/api/script-versions/${enc(vid)}`),
  patch: (vid: string, body: { title?: string; note?: string; settings?: TemplateSettings }) =>
    api.patch<ScriptVersionSummary>(`/api/script-versions/${enc(vid)}`, body),
  remove: (vid: string) => api.delete<{ ok: boolean }>(`/api/script-versions/${enc(vid)}`),
  importText: (vid: string, text: string) =>
    api.post<{ blocks: number; roles_created: number; version: ScriptVersionDetail }>(`/api/script-versions/${enc(vid)}/import`, { text }),
  outline: (vid: string, planId?: string | null) =>
    api.post<Job>(`/api/script-versions/${enc(vid)}/outline${planQuery(planId)}`, {}),
  saveOutline: (vid: string, outline: Outline) => api.put<{ ok: boolean }>(`/api/script-versions/${enc(vid)}/outline`, { outline }),
  scenes: (vid: string, planId?: string | null) =>
    api.post<Job>(`/api/script-versions/${enc(vid)}/scenes${planQuery(planId)}`, {}),
  rewriteScene: (vid: string, sceneId: string, instruction: string, planId?: string | null) =>
    api.post<Job>(`/api/script-versions/${enc(vid)}/scenes/${enc(sceneId)}/rewrite${planQuery(planId)}`, { instruction }),
  approve: (vid: string) => api.post<ScriptVersionSummary>(`/api/script-versions/${enc(vid)}/approve`, {}),
  externalTasks: () => api.get<{ tasks: ExternalTaskInfo[] }>('/api/external-chat/tasks'),
  externalExport: (vid: string, body: ExternalExportBody) =>
    api.post<ExternalPackage>(`/api/script-versions/${enc(vid)}/external/export`, body),
  externalImport: (vid: string, body: ExternalImportBody) =>
    api.post<ExternalImportResult>(`/api/script-versions/${enc(vid)}/external/import`, body),
  bibleExternalExport: (pid: string, body: ExternalExportBody) =>
    api.post<ExternalPackage>(`/api/projects/${enc(pid)}/bible/external/export`, body),
  bibleExternalImport: (pid: string, body: ExternalImportBody) =>
    api.post<ExternalImportResult>(`/api/projects/${enc(pid)}/bible/external/import`, body),
  fork: (vid: string) => api.post<ScriptVersionDetail>(`/api/script-versions/${enc(vid)}/fork`, {}),
  restore: (vid: string) => api.post<ScriptVersionDetail>(`/api/script-versions/${enc(vid)}/restore`, {}),
  diff: (a: string, b: string) => api.get<DiffEntry[]>(`/api/script-versions/${enc(a)}/diff/${enc(b)}`),
  addChapter: (vid: string, title: string, summary = '') =>
    api.post<ScriptChapter>(`/api/script-versions/${enc(vid)}/chapters`, { title, summary }),
  patchChapter: (cid: string, title: string, summary: string) =>
    api.patch<{ ok: boolean }>(`/api/script-chapters/${enc(cid)}`, { title, summary }),
  deleteChapter: (cid: string) => api.delete<{ ok: boolean }>(`/api/script-chapters/${enc(cid)}`),
  addBlock: (
    vid: string,
    body: { chapter_id: string; after_block_id?: string | null; role_id?: string | null; voice_id?: string | null; text?: string; direction?: string; pause_ms?: number },
  ) => api.post<ScriptBlock>(`/api/script-versions/${enc(vid)}/blocks`, body),
  patchBlock: (bid: string, body: BlockPatch) => api.patch<ScriptBlock>(`/api/blocks/${enc(bid)}`, body),
  deleteBlock: (bid: string) => api.delete<{ ok: boolean }>(`/api/blocks/${enc(bid)}`),
  moveBlock: (vid: string, blockId: string, chapterId: string, index: number) =>
    api.post<{ ok: boolean }>(`/api/script-versions/${enc(vid)}/blocks/move`, { block_id: blockId, chapter_id: chapterId, index }),
  previewBlock: (bid: string) => api.post<Job>(`/api/blocks/${enc(bid)}/preview`, {}),
  assets: (pid: string) => api.get<Asset[]>(`/api/projects/${enc(pid)}/assets`),
  uploadAsset: (pid: string, file: File, kind: 'music' | 'sfx', licenseNote: string) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('kind', kind)
    fd.append('license_note', licenseNote)
    return postForm<Asset>(`/api/projects/${enc(pid)}/assets`, fd)
  },
  deleteAsset: (id: string) => api.delete<{ ok: boolean }>(`/api/assets/${enc(id)}`),
}

// ------------------------------------------------------------------ Schritt 6
export const productionApi = {
  plan: (pid: string, versionId?: string | null) =>
    api.get<ProductionPlan>(
      `/api/projects/${enc(pid)}/production/plan${versionId ? `?version_id=${enc(versionId)}` : ''}`,
    ),
  benchmark: (pid: string) => api.post<Job>(`/api/projects/${enc(pid)}/production/benchmark`, {}),
  preview: (pid: string, versionId: string, opts: { insert?: string; script_only?: boolean } = {}) =>
    api.post<Job>(`/api/projects/${enc(pid)}/production/preview`, { version_id: versionId, ...opts }),
  start: (pid: string, versionId: string, withoutSound = false) =>
    api.post<{ production_id: string; job: Job }>(`/api/projects/${enc(pid)}/production/start`, {
      version_id: versionId,
      confirm: true,
      without_sound: withoutSound,
    }),
  list: (pid: string) => api.get<ProductionSummary[]>(`/api/projects/${enc(pid)}/productions`),
  get: (id: string) => api.get<ProductionDetail>(`/api/productions/${enc(id)}`),
  control: (id: string, action: 'pause' | 'resume' | 'cancel') =>
    api.post<Job>(`/api/productions/${enc(id)}/control`, { action }),
  update: (id: string) => api.post<Job>(`/api/productions/${enc(id)}/update`, {}),
  remove: (id: string) => api.delete<{ ok: boolean }>(`/api/productions/${enc(id)}`),
  rerender: (key: string) => api.post<Job>(`/api/renders/${enc(key)}/rerender`, {}),
  choose: (key: string, variant: number) =>
    api.put<{ ok: boolean; hint: string }>(`/api/renders/${enc(key)}/choice`, { variant }),
}

// ------------------------------------------------------------------ Medien-URLs (HTTP-Range)
export const media = {
  sourceOriginal: (id: string) => `/api/media/sources/${enc(id)}/original`,
  /** Experimentelle Dialogspur (abgeleitet, das Original bleibt unverändert) */
  sourceDialogue: (id: string) => `/api/media/sources/${enc(id)}/dialogue`,
  sourceAnalysis: (id: string) => `/api/media/sources/${enc(id)}/analysis`,
  clip: (id: string) => `/api/media/clips/${enc(id)}`,
  candidate: (id: string) => `/api/media/candidates/${enc(id)}`,
  versionReference: (id: string) => `/api/media/voice-versions/${enc(id)}/reference`,
  render: (id: string) => `/api/media/renders/${enc(id)}`,
  export: (id: string) => `/api/media/exports/${enc(id)}`,
  exportDownload: (id: string) => `/api/media/exports/${enc(id)}?download=1`,
  asset: (id: string) => `/api/media/assets/${enc(id)}`,
  cover: (projectId: string, bust?: string) =>
    `/api/media/projects/${enc(projectId)}/cover${bust ? `?v=${enc(bust)}` : ''}`,
  jobResult: (jobId: string) => `/api/media/jobs/${enc(jobId)}/result`,
}

/** Text herunterladen (z. B. Transkript-Export) – nutzt Cookies, kein Token in der URL. */
export function fetchText(path: string): Promise<string> {
  return request<string>(path, { method: 'GET', asText: true })
}
