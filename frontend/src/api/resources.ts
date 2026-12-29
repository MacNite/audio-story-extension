/**
 * Zusätzliche Audioressourcen: Bibliothek des Projekts (Schritt 1) und ihre Platzierung in der Abspielfolge
 * (Schritte 5 und 7). Die Dateien sind nie Quellen: Sie werden weder transkribiert noch ausgewertet und
 * vollständig und unverändert abgespielt.
 */
import { api } from './client'
import type { UploadInfo } from './types'

const enc = encodeURIComponent

export type Placement = 'book_start' | 'book_end' | 'chapter_start' | 'chapter_end' | 'between' | 'manual'
export type CueScope = Exclude<Placement, 'manual'> | 'scene_start' | 'scene_end' | 'block_before' | 'block_after'
export type CueLayer = 'script' | 'production'
export type CueOrigin = 'default' | CueLayer

export interface AudioResource {
  id: string
  title: string
  original_filename: string
  ext: string
  resource_type: string
  default_placement: Placement
  enabled: boolean
  status: 'checking' | 'ready' | 'error'
  error: string | null
  notes: string[]
  file_missing: boolean
  sha256: string
  size_bytes: number
  codec: string | null
  lossy: boolean
  duration_s: number
  sample_rate: number | null
  channels: number | null
  bit_rate: number | null
  rights_confirmed_at: string | null
  license_code: string
  license_version: string
  license_label: string
  author: string
  source_url: string
  license_note: string
  license_problem: string | null
  usage: { cues: number; versions: { number: number; title: string; cues: number }[]; productions: number }
  url: string
  download: string
  created_at: string
}

export interface ResourceList {
  resources: AudioResource[]
  types: { code: string; label: string; placement: Placement }[]
  placements: { code: Placement; label: string }[]
  licenses: { code: string; label: string }[]
  rights_statement: string
}

export type ResourcePatch = Partial<
  Pick<
    AudioResource,
    | 'title'
    | 'resource_type'
    | 'default_placement'
    | 'enabled'
    | 'license_code'
    | 'license_version'
    | 'author'
    | 'source_url'
    | 'license_note'
  >
>

export interface CueRule {
  placement?: Placement | null
  skip?: string[] | null
  excluded?: boolean | null
}

export interface Cue {
  id: string
  resource_id: string
  base_cue_id: string | null
  scope: CueScope
  target_sid: string | null
  target_label?: string
  enabled: boolean
}

export interface LayerState {
  revision: number
  rules: Record<string, CueRule>
  order: Record<string, string[]>
  skip_all: boolean
  cues: Cue[]
}

export interface CueUse {
  key: string
  resource_id: string
  scope: CueScope
  target_sid: string | null
  target_label: string
  origin: CueOrigin
  count: number
  stale: boolean
  inactive_reason: string | null
}

export interface CueProblem {
  code: string
  message: string
  hint: string
  resource_id: string
  cue_id: string | null
  blocking: boolean
}

export interface InsertEntry {
  kind: 'insert'
  key: string
  anchor: string
  scope: CueScope
  origin: CueOrigin
  resource_id: string
  title: string
  start: number
  duration: number
}

export interface NarrationEntry {
  kind: 'narration'
  start: number
  duration: number
  first: string
  last: string
  blocks: number
}

export type SequenceEntry = InsertEntry | NarrationEntry

export interface SequenceChapter {
  sid: string
  idx: number
  title: string
  start: number
  duration: number
  entries: SequenceEntry[]
}

export interface CueResult {
  uses: CueUse[]
  problems: CueProblem[]
  sequence: SequenceChapter[]
  total_seconds: number
  count: number
  added_seconds: number
  added_bytes: number
}

export interface CueStructureChapter {
  sid: string
  idx: number
  title: string
  empty: boolean
  scenes: { id: string; label: string; empty: boolean }[]
  blocks: { sid: string; label: string; scene_id: string }[]
}

export interface CueOverview {
  version: { id: string; number: number; status: string; title: string }
  structure: CueStructureChapter[]
  layers: Record<CueLayer, LayerState>
  script: CueResult
  production: CueResult
  estimated: boolean
}

export const resourceApi = {
  list: (pid: string) => api.get<ResourceList>(`/api/projects/${enc(pid)}/resources`),
  openUploads: (pid: string) => api.get<UploadInfo[]>(`/api/projects/${enc(pid)}/uploads?purpose=resource`),
  createUpload: (pid: string, filename: string, size: number, resourceType: string | null) =>
    api.post<UploadInfo>(`/api/projects/${enc(pid)}/uploads`, {
      filename,
      size,
      purpose: 'resource',
      resource_type: resourceType ?? undefined,
    }),
  completeUpload: (uploadId: string) => api.post<AudioResource>(`/api/uploads/${enc(uploadId)}/complete`, {}),
  patch: (id: string, body: ResourcePatch) => api.patch<AudioResource>(`/api/resources/${enc(id)}`, body),
  rights: (id: string, confirmed: boolean) => api.post<AudioResource>(`/api/resources/${enc(id)}/rights`, { confirmed }),
  verify: (id: string) => api.post<unknown>(`/api/resources/${enc(id)}/verify`, {}),
  remove: (id: string, force = false) =>
    api.delete<{ ok: boolean; file_removed: boolean }>(`/api/resources/${enc(id)}${force ? '?force=true' : ''}`),
  /** `base`: Reihenfolge, von der die Änderung ausgeht – weicht der Server ab, antwortet er mit 409 */
  order: (pid: string, ids: string[], base: string[]) =>
    api.post<{ ok: boolean }>(`/api/projects/${enc(pid)}/resources/order`, { ids, base }),
  cues: (versionId: string) => api.get<CueOverview>(`/api/script-versions/${enc(versionId)}/cues`),
  saveCues: (versionId: string, layer: CueLayer, state: LayerState) =>
    api.put<CueOverview>(`/api/script-versions/${enc(versionId)}/cues/${layer}`, state),
}

export const resourceKeys = {
  list: (pid: string) => ['p', pid, 'resources'] as const,
  uploads: (pid: string) => ['p', pid, 'resource-uploads'] as const,
  // Unter der Skriptfassung, damit jede Änderung am Text auch veraltete Ziele sofort zeigt
  cues: (pid: string, versionId: string) => ['p', pid, 'script-version', versionId, 'cues'] as const,
}
