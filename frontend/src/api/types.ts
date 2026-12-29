/** Typen der Hörwerk-REST-API (siehe backend/hoerwerk/api/*.py). */
import type { Effective as TextAIEffective } from './textai'

export type StepStatus =
  | 'offen'
  | 'in_arbeit'
  | 'laeuft'
  | 'fertig'
  | 'freigegeben'
  | 'veraltet'
  | 'fehler'
  | 'gesperrt'
  /** Optionaler Schritt (Soundstudio bei Hörbüchern) – blockiert nichts. */
  | 'optional'

export interface StepError {
  job_id: string
  kind: string
  message: string | null
  hint: string | null
}

export interface StepInfo {
  n: number
  key: string
  title: string
  status: StepStatus
  detail: string
  next_action: string
  stale: string[]
  last_error?: StepError
}

export type ProjectVisibility = 'private' | 'shared'
export type ProjectKind = 'audiobook' | 'radio_play'

export type SpeakerMode = 'one_to_one' | 'separate'

/** Schritt 1: jede Datei ein eigenes Werk, oder alle Dateien zusammen ein Werk in der festgelegten Reihenfolge */
export type SourceMode = 'separate_books' | 'same_book_chapters'

export interface Project {
  id: string
  title: string
  description: string
  meta: Record<string, string>
  has_cover: boolean
  last_step: number
  sources: number
  duration_s: number
  created_at: string
  updated_at: string
  voices_adopted_at: string | null
  speakers_confirmed_at: string | null
  /** Schritt 3: eine Person = eine Rolle, oder Sprecher und Rollen unabhängig */
  speaker_mode?: SpeakerMode
  /** private: nur der Eigentümer; shared: alle angemeldeten Benutzer */
  visibility: ProjectVisibility
  /** Hörbuch (bisheriger Ablauf) oder Hörspiel (Soundstudio standardmäßig an) */
  kind: ProjectKind
  /** Soundstudio für dieses Projekt eingeschaltet */
  sound_enabled: boolean
  source_mode: SourceMode
  /** Schritt 5: Text-KI nur mit den bestätigten Rollen aus Schritt 3 */
  existing_roles_only: boolean
  owner: { id: string; username: string } | null
  is_owner: boolean
  /** Eigentümer oder Administration: Sichtbarkeit, KI-Datenumfang, Löschen */
  can_manage: boolean
  steps?: StepInfo[]
  current_step?: { n: number; title: string; status: StepStatus }
  active_jobs?: number
}

export type JobStatus = 'queued' | 'waiting' | 'running' | 'paused' | 'succeeded' | 'failed' | 'cancelled'

export interface JobProgress {
  step?: string
  chapter?: string
  done?: number
  total?: number
  eta_seconds?: number | null
  message?: string
  block?: string
}

export interface Job {
  id: string
  project_id: string | null
  kind: string
  label: string
  status: JobStatus
  control: string
  params: Record<string, unknown>
  result: Record<string, unknown>
  progress: JobProgress
  error: string | null
  error_hint: string | null
  /** Fehlerklasse (z. B. auth, rate_limited) und konkrete Abhilfe – nur bei Text-KI-Aufträgen gesetzt. */
  error_code?: string | null
  error_remedy?: string | null
  attempts: number
  created_at: string | null
  started_at: string | null
  finished_at: string | null
}

export const ACTIVE_JOB_STATES: readonly JobStatus[] = ['queued', 'waiting', 'running', 'paused']
export const TERMINAL_JOB_STATES: readonly JobStatus[] = ['succeeded', 'failed', 'cancelled']

export interface DiskStatus {
  total: number
  used: number
  free: number
}

// ---------------------------------------------------------------- Schritt 1
export interface SourceChapter {
  idx: number
  title: string
  start: number
  end: number
}

export type SourceStatus = 'uploaded' | 'analyzing' | 'ready' | 'error'
export type TranscriptStatus = 'none' | 'queued' | 'running' | 'ready' | 'approved' | 'error'

export interface Source {
  id: string
  project_id: string
  original_filename: string
  display_name: string
  ext: string
  sha256: string
  size_bytes: number
  format_name: string | null
  codec: string | null
  duration_s: number | null
  sample_rate: number | null
  channels: number | null
  bit_rate: number | null
  tags: Record<string, string>
  sort_order: number
  use_text: boolean
  use_voice: boolean
  rights_confirmed_at: string | null
  duplicate_of_id: string | null
  status: SourceStatus
  error: string | null
  transcript_status: TranscriptStatus | string
  transcript_rev: number
  transcript_approved_at: string | null
  diarization_status: string
  segments: number
  chapters: SourceChapter[]
  has_peaks: boolean
}

export interface SourceList {
  sources: Source[]
  disk: DiskStatus
  rights_statement: string
}

export interface UploadInfo {
  id: string
  filename: string
  size: number
  offset: number
  status: 'open' | 'complete' | 'aborted'
  source_id: string | null
  chunk_size: number
  /** Nur beim Abruf eines offenen Uploads: CRC-32 über Anfang/Ende der empfangenen Bytes (je probe_bytes) */
  probe_bytes?: number
  head_crc32?: number
  tail_crc32?: number
}

export interface Peaks {
  duration: number
  points: number
  peaks: number[]
}

export interface RegionPeaks {
  start: number
  end: number
  peaks: number[]
}

// ---------------------------------------------------------------- Schritt 2
export interface Word {
  w: string
  s: number
  e: number
  p?: number
}

export interface Segment {
  id: string
  source_id: string
  chapter_idx: number
  position: number
  start: number
  end: number
  text: string
  words: Word[]
  uncertain: boolean
  edited: boolean
  speaker_id: string | null
  role_id: string | null
  speaker_overlap: boolean
  speaker_ambiguous: boolean
  speaker_manual: boolean
  source_name?: string
}

export interface Transcript {
  source_id: string
  status: string
  rev: number
  approved_at: string | null
  undo_available: number
  segments: Segment[]
  uncertain_count: number
}

export interface BoundaryIssue {
  segment_id: string
  kind: string
  at: number
  words?: string
  gap?: number
}

export interface BoundaryCheck {
  issues: BoundaryIssue[]
  checked: number
}

// ---------------------------------------------------------------- Schritt 3
export interface Clip {
  id: string
  speaker_id: string
  source_id: string
  start: number
  end: number
  duration: number
  ref_text: string
  ref_text_edited: boolean
  score: number
  metrics: Record<string, number>
  warnings: string[]
  favorite: boolean
  manual: boolean
}

export interface Speaker {
  id: string
  label: string
  name: string
  color: string
  source_id: string
  source_name: string
  speech_seconds: number
  segments: number
  ambiguous: number
  overlap: number
  manual: boolean
  clips: Clip[]
  has_embedding: boolean
  /** Vom Nutzer als „eine Person“ bestätigt – bleibt bei jeder neuen Analyse erhalten. */
  verified: boolean
  aliases: string[]
  /** Folgen, in denen die Stimme vorkommt. */
  sources: { id: string; seconds: number; segments: number }[]
}

/** Was eine Textstelle über „Wer spricht?“ verrät (serverseitig regelbasiert geprüft). */
export type EvidenceKind = 'self' | 'narration' | 'addressed' | 'quoted' | 'mentioned' | 'speech'

export interface Evidence {
  segment_id: string
  quote: string
  kind?: EvidenceKind
}

/** Vorschlag, eine bestätigte Rolle zusätzlich mit einem Sprecher zu verknüpfen. */
export interface RoleProposal {
  speaker_id: string
  confidence: number
  support?: EvidenceKind
  evidence?: Evidence[]
  reason?: string
}

export interface Role {
  id: string
  name: string
  description: string
  kind: 'character' | 'narrator'
  color: string
  speaker_ids: string[]
  voice_id: string | null
  suggested: boolean
  confirmed: boolean
  confidence: number | null
  evidence: Evidence[]
  /** Herkunft: speaker (Sprechererkennung), manual, import (Manuskript), bible, outline (Handlungsplan). */
  origin: RoleOrigin
  /** Ausdrückliche Verknüpfung mit einer Figur der Serienbibel. */
  bible_name: string | null
  /** Stimmvorgabe für das Stimmdesign: Beschreibung und Probesatz. */
  voice_instruct: string
  voice_sample: string
  voice_brief_origin: BriefOrigin
  proposals?: RoleProposal[]
}

export type RoleOrigin = 'speaker' | 'manual' | 'import' | 'bible' | 'outline' | ''
export type BriefOrigin = 'rules' | 'ai' | 'manual' | ''

/** Besetzungsabgleich: Rollen, Bibel-Figuren und Namen aus dem Handlungsplan in einer Liste. */
export type CastingStatus = 'role_missing' | 'voice_missing' | 'locked' | 'confirm' | 'ready'

export interface CastingVoice {
  id: string
  name: string
  kind: VoiceKind
  locked: boolean
  confirmed: boolean
  versions: number
  candidates: number
}

export interface CastingPerson {
  /** Rollen-ID, sonst `bible:<name>` bzw. `outline:<name>`. */
  key: string
  name: string
  role_id: string | null
  role_kind: 'character' | 'narrator' | null
  role_origin: RoleOrigin | null
  color: string | null
  description: string
  bible_name: string | null
  bible_description: string
  /** Wie Rolle und Figur zusammengefunden haben. */
  bible_match: 'linked' | 'name' | 'partial' | null
  linked_name: string | null
  blocks: number
  scenes: number
  voice: CastingVoice | null
  brief: { instruct: string; sample: string; origin: BriefOrigin }
  status: CastingStatus
  ignored: boolean
  /** Rolle hat Hörproben aus Schritt 3 – Stimmdesign ist für sie nicht vorgesehen */
  reference_required?: boolean
}

export interface CastingOverview {
  persons: CastingPerson[]
  summary: Record<CastingStatus, number> & { total: number; script_missing: number; ignored: number }
  status_labels: Record<CastingStatus, string>
  script: { version_id: string; number: number; status: string; title: string } | null
  bible: { characters: number } | null
  /** Projekt lässt nur vorhandene Rollen zu: hier entstehen keine neuen */
  existing_roles_only?: boolean
}

export interface CastingDesignResult {
  started: { role_id: string; name: string; voice_id: string; job: Job }[]
  skipped: { role_id: string; name: string; reason: string }[]
}

export interface SpeakerMatch {
  id: string
  a: string
  b: string
  /** Kosinus-Ähnlichkeit – keine Wahrscheinlichkeit, daher nur als Einstufung (tier) anzeigen. */
  similarity: number
  tier: 'reliable' | 'review'
  status: MatchStatus
}

export type MatchStatus = 'pending' | 'later' | 'unsure'

export type DiarizePreset = 'fast' | 'balanced' | 'accurate'

export interface DiarizeDefault {
  preset: DiarizePreset | null
  model: string
  installed: boolean
}
export interface DiarizePresetInfo {
  key: DiarizePreset
  label: string
  help: string
  model: string
  installed: boolean
}

export interface DiarizeOptions {
  /** Richtwert je Quelle; 0 = keine Angabe. Begrenzt nichts. */
  expected_speakers?: number
  preset?: DiarizePreset
  source_ids?: string[]
  isolated?: boolean
  /** Von Hand geleerte Passagen wieder automatisch zuordnen lassen */
  reopen_empty?: boolean
}

export interface SpeakerSource {
  id: string
  name: string
  duration: number | null
  analyzed: boolean
  speakers: number
  /** Hinweis, wenn erkannte und erwartete Anzahl abweichen. */
  hint: string | null
  model: string | null
  preset: DiarizePreset | null
  isolated: boolean
  analyzed_at: string | null
  dialogue_track: boolean
}

export interface DiarizePreview {
  hours: number
  kept_segments: number
  manual_segments: number
  recomputed_segments: number
  /** Passagen, deren Zuordnung von Hand entfernt wurde */
  empty_segments?: number
  protected_speakers: number
  automatic_speakers: number
}

export interface VoiceExample {
  source_id: string
  start: number
  end: number
  quality: number
}

export type ReviewKind = 'mixed' | 'duplicate' | 'cross' | 'weak' | 'open'

export interface ReviewItem {
  id: string
  kind: ReviewKind
  speaker_ids: string[]
  seconds: number
  reason: string
  match_id?: string
  tier?: 'reliable' | 'review'
  status?: MatchStatus
  action?: 'refresh' | 'listen'
  source_id?: string
  start?: number
  count?: number
  examples?: VoiceExample[]
}

export interface MergePreview {
  target: string
  others: string[]
  segments: number
  moved_segments: number
  sources: string[]
  roles: string[]
  /** Widersprüche zu früheren Entscheidungen – brauchen eine ausdrückliche Bestätigung. */
  conflicts: string[]
  warnings: string[]
}

export interface SpeakerComparison {
  sides: { id: string; examples: VoiceExample[] }[]
  preview: MergePreview
}

export interface TimelineSegment {
  id: string
  start: number
  end: number
  speaker_id: string | null
  text: string
  manual: boolean
  uncertain: boolean
  overlap: boolean
  role_id?: string | null
  role_manual?: boolean
  /** Nur mit `detail`: */
  chapter_idx?: number
  edited?: boolean
  /** Wortzeiten passen zum Text; sonst brauchen Schnitte eine bestätigte Zeit. */
  word_times?: boolean
}

export interface SpeakerTimelineData {
  source_id: string
  /** Stand der Zuordnung; Schreibzugriffe nennen ihn (Konflikterkennung) */
  revision?: string
  duration: number | null
  /** Beginn, Ende, Sprecher, manuell (0/1), unsicher (0/1) */
  turns: [number, number, string, number, number][]
  segments: TimelineSegment[]
}

/** Wort, Anfang, Ende (Sekunden), Zeichenbereich im Abschnittstext (Codepunkte) */
export type TimedWord = [string, number, number, number, number]

export interface SegmentProgress {
  total: number
  done: number
  no_speaker: number
  no_role: number
  unclear_role: number
  manual: number
  automatic: number
  unsure: number
}

export interface ModeConflict {
  kind: 'speaker' | 'role'
  id: string
  name: string
  partners: { id: string; name: string; linked: boolean; segments: number; example: { source_id: string; start: number } | null }[]
}

export interface EditorSource {
  id: string
  name: string
  duration: number | null
  blocked: 'rights' | 'unused' | 'transcript' | null
  busy: { kind: string; label: string; job_id: string; status: string } | null
  analyzed: boolean
  progress: SegmentProgress
}

export interface UndoInfo {
  id?: string
  kind: string
  label: string
  at: string
}

export interface EditorOverview {
  mode: SpeakerMode
  mode_chosen: boolean
  conflicts: ModeConflict[]
  sources: EditorSource[]
  confirmation: {
    blockers: string[]
    open: { no_speaker: number; no_role: number; unclear_role: number; segments: number }
    sources: { id: string; name: string; open: number }[]
    confirmed_at: string | null
    stale: boolean
  }
  undo: UndoInfo | null
}

export interface AssignChange {
  action: 'keep' | 'assign' | 'create' | 'clear'
  id?: string
  name?: string
  kind?: 'character' | 'narrator'
}

/** Teil eines Abschnitts: Zeichenbereich (Codepunkte) und – falls nötig – bestätigte Schnittzeiten */
export interface AssignPart {
  segment_id: string
  from_char?: number
  to_char?: number
  from_time?: number
  to_time?: number
}

export interface AssignRequest {
  source_id: string
  expected_revision: string
  segment_ids: string[]
  parts: AssignPart[]
  speaker: AssignChange
  role: AssignChange
  link_speaker_to_role: boolean
}

export interface AssignResult {
  revision: string
  segment_ids: string[]
  segments: TimelineSegment[]
  created_speaker_id: string | null
  created_role_id: string | null
  linked: { speaker_id: string; role_id: string }[]
  progress: SegmentProgress
  undo: UndoInfo | null
}

/** Ergebnis des Auftrags „speaker_split“: Vorschlag für die zweite Stimme. */
export interface SplitSuggestion {
  segment_ids: string[]
  uncertain_ids: string[]
  level: 'clear' | 'unclear' | 'unlikely'
}

export interface SpeakerOverview {
  speakers: Speaker[]
  matches: SpeakerMatch[]
  roles: Role[]
  sources: SpeakerSource[]
  analysis: {
    expected_speakers: number | null
    preset: DiarizePreset | null
    presets: DiarizePresetInfo[]
    /** Gilt ohne Auswahl; `preset` ist null, wenn keine Stufe das eingestellte Modell verwendet */
    default: DiarizeDefault
    isolation_available: boolean
  }
  undo: UndoInfo | null
}

// ---------------------------------------------------------------- Schritt 4
export interface ParamSpec {
  key: string
  label: string
  min: number
  max: number
  step: number
  default: number
  help: string
  post: boolean
}

export interface TtsEngine {
  engine: string
  label: string
  clone: boolean
  design: boolean
  standard: boolean
  languages: string[]
  cpu_note: string
  params: ParamSpec[]
  available: boolean
  unavailable_reason: string | null
  test_only: boolean
}

export interface VoiceVersion {
  id: string
  voice_id: string
  version: number
  engine: string
  model_id: string
  model_revision: string
  ref_text: string | null
  has_ref_audio: boolean
  standard_voice: string | null
  params: Record<string, number>
  origin: Record<string, unknown>
  consent_id: string | null
  confirmed_at: string | null
  created_at: string
  /** Passt die gespeicherte Herkunft noch zum Stand von Schritt 3? */
  basis: VersionBasis
}

export interface VersionBasis {
  status: 'none' | 'current' | 'clip_deleted' | 'clip_changed' | 'speaker_mismatch' | 'source_blocked'
  messages: string[]
  speaker_name: string
  source_name: string
}

/** Hörprobe aus Schritt 3 als mögliche Stimmgrundlage einer Rolle. */
export interface BasisClip {
  id: string
  speaker_id: string | null
  speaker_name: string
  source_id: string
  source_name: string
  start: number
  end: number
  duration: number
  ref_text: string
  score: number
  favorite: boolean
  warnings: string[]
  /** Warum die Probe nicht als Referenz taugt (null = geeignet) */
  problem: string | null
}

export interface RoleBasis {
  /** Rolle hat zugeordnete Hörproben: Referenzstimme ist verbindlich */
  required: boolean
  suggested_clip_id: string | null
  message: string | null
  clips: BasisClip[]
}

export interface VoiceCandidate {
  id: string
  instruct: string
  text: string
  seed: number
  engine: string
  model_id: string
  duration: number | null
  selected: boolean
  created_at: string
}

export interface Consent {
  id: string
  scope: string
  statement: string
  confirmed_by: string
  confirmed_at: string
  speaker_id: string | null
  source_ids: string[]
  revoked_at: string | null
}

export type VoiceKind = 'design' | 'standard' | 'reference'

export interface Voice {
  id: string
  name: string
  kind: VoiceKind
  role_id: string | null
  locked: boolean
  current_version_id: string | null
  roles: string[]
  versions: VoiceVersion[]
  candidates: VoiceCandidate[]
  consents: Consent[]
  consent_active: boolean
}

export interface VoiceList {
  voices: Voice[]
  role_basis: Record<string, RoleBasis>
  clone_engine: { ready: boolean; message: string | null }
  consent_statement: string
  test_mode: boolean
}

// ---------------------------------------------------------------- Schritt 5
export interface NamedThing {
  name: string
  description: string
}
export interface Relation {
  a: string
  b: string
  relation: string
}
export interface EventItem {
  description: string
  source_ref: string
}
export interface BibleContent {
  premise: string
  setting: string
  tone: string
  characters: NamedThing[]
  relationships: Relation[]
  events: EventItem[]
  open_threads: EventItem[]
}

export interface Bible {
  content: BibleContent | null
  version: number
  edited: boolean
  stale: boolean
  /** Was sich seit der Erstellung geändert hat */
  stale_reasons: string[]
  /** „Nur vorhandene Rollen“: warum diese Bibel nicht als Grundlage taugt */
  role_problem: string | null
  updated_at?: string
  provenance?: { manual?: boolean; external_chat?: boolean; [k: string]: unknown }
}

/** Externer Chat: Auftragspaket für einen beliebigen Chat, Antwort als JSON zurück. */
export type ExternalTask = 'outline' | 'chapter' | 'scene' | 'bible'

export interface ExternalExportBody {
  task: ExternalTask
  chapter_index?: number | null
  scene_id?: string | null
  instruction?: string
  only_missing?: boolean
  ack: boolean
}

export interface ExternalPackage {
  task: ExternalTask
  filename: string
  markdown: string
  categories: string[]
  scene_ids: string[]
}

export interface ExternalImportBody {
  task: ExternalTask
  chapter_index?: number | null
  scene_id?: string | null
  text: string
  replace_existing?: boolean
}

export type ExternalImportResult =
  | {
      ok: true
      task: ExternalTask
      written?: string[]
      skipped?: string[]
      missing?: string[]
      chapters?: number
      renamed_scene_ids?: number
      bible_version?: number
      version?: ScriptVersionDetail
    }
  | { ok: false; problems: string[]; correction_prompt: string }

export interface ExternalTaskInfo {
  id: ExternalTask
  label: string
  categories: string[]
}

export type ScriptStatus = 'draft' | 'approved' | 'archived'

export interface ScriptVersionSummary {
  id: string
  number: number
  status: ScriptStatus
  mode: 'template' | 'import' | 'transcript'
  title: string
  note: string
  created_at: string
  updated_at: string
  approved_at: string | null
  parent_id: string | null
}

export interface ScriptList {
  versions: ScriptVersionSummary[]
  draft_id: string | null
  approved_ids: string[]
  role_policy: RolePolicySummary
}

export interface RolePolicySummary {
  existing_roles_only: boolean
  /** Bestätigte Rollen aus Schritt 3 */
  allowed: { id: string; name: string; kind: Role['kind'] }[]
  unconfirmed: number
  blocker: { message: string; hint: string | null } | null
}

export interface SceneOutline {
  id: string
  summary: string
  roles: string[]
  target_words: number
}
export interface ChapterOutline {
  title: string
  summary: string
  scenes: SceneOutline[]
}
export interface Outline {
  title?: string
  logline?: string
  chapters?: ChapterOutline[]
  running_summary?: Record<string, string>
  provenance?: { external_chat?: boolean; [k: string]: unknown }
}

export interface ScriptChapter {
  id: string
  idx: number
  title: string
  summary: string
  stable_id: string
}

export interface SfxRef {
  asset_id: string
  /** Versatz ab Blockbeginn in Millisekunden */
  offset_ms?: number
  gain_db?: number
}

export interface MusicRef {
  asset_id?: string
  stop?: boolean
  gain_db?: number
}

export interface ScriptBlock {
  id: string
  stable_id: string
  chapter_id: string
  position: number
  scene_id: string
  role_id: string | null
  voice_id: string | null
  text: string
  direction: string
  pause_ms: number
  sfx: SfxRef[]
  music: MusicRef | null
  manual: boolean
  origin: string
  words: number
  has_bracket_direction: boolean
}

export interface MissingCastingRole {
  role_id: string | null
  name: string
  blocks: number
}

export interface ApprovalProblem {
  reason: 'no_text' | 'empty_block' | 'bracket_direction' | 'missing_casting' | 'role_conflict' | string
  message: string
  block_id?: string
  role_id?: string | null
  role_name?: string
  blocks?: number
}

export interface ScriptStats {
  words: number
  seconds: number
  /** Rollenname → Anzahl Blöcke ohne bestätigte Stimme */
  missing_casting: Record<string, number>
  /** Dieselbe Angabe je Rolle mit ID (neuere Server) */
  missing_casting_roles?: MissingCastingRole[]
  per_chapter: Record<string, { words: number; seconds: number; blocks: number }>
  estimate_basis: string
}

export interface ScriptVersionDetail extends ScriptVersionSummary {
  settings: TemplateSettings
  outline: Outline
  bible_version: number | null
  chapters: ScriptChapter[]
  blocks: ScriptBlock[]
  stats: ScriptStats
  /** Gründe gegen eine Freigabe laut Server (Stand der letzten Abfrage) */
  approval_problems?: ApprovalProblem[]
  /** Was sich seit der Erzeugung geändert hat (Quellen, Rollenvorgabe …) */
  stale_reasons?: string[]
}

export interface TemplateSettings {
  plot?: string
  questions?: string
  audience?: string
  perspective?: string
  tone?: string
  target_minutes?: number
  chapters?: number
  roles?: string[]
  /** Vom Server aus `roles` aufgelöst */
  role_ids?: string[]
}

export interface DiffEntry {
  /** `chapter`: Kapitel hinzugefügt/entfernt/umbenannt/verschoben; fehlt bei älteren Servern (= Block) */
  kind?: 'block' | 'chapter'
  stable_id: string
  change: 'added' | 'changed' | 'removed'
  fields?: string[]
  old?: ScriptBlock
  new?: ScriptBlock
  old_title?: string
  new_title?: string
  old_chapter?: string
  new_chapter?: string
}

export interface Asset {
  id: string
  kind: 'music' | 'sfx'
  name: string
  duration: number | null
  license_note: string
}

// ---------------------------------------------------------------- Schritt 6
export interface PlanProblem {
  kind: 'approval' | 'voice' | 'benchmark' | 'storage' | string
  message: string
  hint: string
}

export interface Estimate {
  sentences: number
  cached: number
  audio_seconds: number
  compute_seconds: number | null
  mix_seconds: number | null
  unknown_engines: string[]
  bytes_needed: number
  basis: Record<string, { rtf: number; measured_at: string; cpu_threads: number }>
  chapters?: { idx: number; title: string; sentences: number }[]
  /** Anteil der zusätzlichen Audioressourcen (in bytes_needed bereits enthalten) */
  insert_seconds?: number
  insert_bytes?: number
}

export interface PlanVoice {
  voice_id: string
  name: string
  engine: string
  version: number
  allowed: boolean
  reason: string
  roles: string[]
}

export interface ProductionPlan {
  version: { id: string; number: number; status: ScriptStatus; title: string } | null
  draft_id: string | null
  estimate: Estimate | null
  voices: PlanVoice[]
  disk: DiskStatus
  problems: PlanProblem[]
  ready: boolean
  /** Zusätzliche Audioressourcen der Abspielfolge */
  resources?: { count: number; added_seconds: number; added_bytes: number; skipped: boolean } | null
}

export interface ExportFile {
  id: string
  kind: 'm4b' | 'mp3_full' | 'mp3_chapter' | 'wav_master' | 'preview' | string
  chapter_idx: number | null
  title: string
  size: number
  duration: number | null
  probe: {
    codec?: string
    sample_rate?: number
    channels?: number
    chapters?: number
    format?: string
    tags?: Record<string, string>
  }
  url: string
  download: string
}

export interface ProductionSummary {
  id: string
  kind: 'full' | 'preview'
  status: string
  created_at: string | null
  finished_at: string | null
  version: { id: string; number: number; title: string } | null
  job: Job | null
  stale_reasons: string[]
  exports: ExportFile[]
  /** Eingemischter Vertonungsplan (Soundstudio); null = ohne Geräusche produziert */
  sound?: { plan_number: number | null; events: number } | null
  /** Eingefrorene Audioressourcen; `outside`/`boundary` nur bei Vorschauen */
  resources?: { skipped: boolean; count: number; seconds: number; outside: number | null; boundary: boolean; titles: string[] } | null
}

export interface RenderVariant {
  id: string
  variant: number
  status: 'ok' | 'warn' | 'failed'
  qc: { flags?: string[]; metrics?: Record<string, number>; expected_s?: number }
  duration: number | null
  url: string
}

export interface ProductionSentence {
  key: string
  text: string
  index: number
  selected_variant: number | null
  variants: RenderVariant[]
}

export interface ProductionBlock {
  block_id: string
  stable_id: string
  role_id: string | null
  sentences: ProductionSentence[]
}

export interface ProductionChapter {
  idx: number
  title: string
  blocks: ProductionBlock[]
  done: number
  total: number
  warnings: number
}

export interface ProductionDetail extends ProductionSummary {
  chapters: ProductionChapter[]
}

// ---------------------------------------------------------------- System
export interface WorkerInfo {
  role: string
  host: string
  test_mode: boolean
  cpu_threads: number
  ts: number
  tts?: TtsEngine[]
  modules?: Record<string, boolean>
}

export interface SystemStatus {
  version: string
  test_mode: boolean
  test_mode_mismatch: string[]
  disk: DiskStatus
  workers: Record<string, WorkerInfo | null>
  heavy_slots: { in_use: number | null; limit: number }
  cpu_threads: number
  ffmpeg: boolean
}

export interface PublicStatus {
  test_mode: boolean
  version: string
}

export interface CatalogModel {
  key: string
  group: string
  worker: string
  label: string
  purpose: string
  source: string
  license: string
  approx_bytes: number
  required: boolean
  installed: boolean
  installed_bytes: number
  note: string
  selected: boolean
}

export interface OllamaHealth {
  ok: boolean
  url: string
  version?: string
  models: string[]
  model?: string
  model_installed?: boolean
  error?: string
  hint: string | null
}

export interface SetupOverview {
  test_mode: boolean
  models: CatalogModel[]
  models_dir_bytes: number
  disk_models: DiskStatus | null
  ollama: OllamaHealth & {
    settings: { url: string; model: string; num_ctx: number }
    options: { model: string; label: string; approx_bytes: number }[]
  }
  /** Bereitschaft der Text-KI je Aufgabe – ohne Netzwerkzugriff ermittelt. */
  text_ai?: { mode: 'local' | 'hybrid' | 'external'; tasks: TextAIEffective[] }
  tts_engines: TtsEngine[]
  piper_voices: { id: string; label: string; installed?: boolean }[]
  prerequisites: { what: string; fix: string }[]
  /** Hinweise, die unabhängige Schritte nicht blockieren (z. B. Text-KI nicht erreichbar). */
  warnings?: { what: string; fix: string }[]
  ready: boolean
}

export interface Me {
  id: string
  username: string
  csrf_token: string
  is_admin: boolean
  /** Darf Übertragungen an externe Text-KI freigeben (Administration immer). */
  allow_external_ai: boolean
  /** Darf Online-Geräuschsuchen (Freesound/Openverse) für Projekte freigeben (Administration immer). */
  allow_online_sound: boolean
  /** Neues Konto oder zurückgesetztes Passwort: erst ein eigenes Passwort festlegen. */
  must_change_password: boolean
}

export interface UserAccount {
  id: string
  username: string
  is_admin: boolean
  disabled: boolean
  allow_external_ai: boolean
  allow_online_sound: boolean
  must_change_password: boolean
  created_at: string | null
  last_login_at: string | null
  projects_owned: number
  is_self: boolean
}

/** Live-Ereignis aus /api/events */
export interface LiveEvent<T = unknown> {
  type: string
  project_id: string | null
  data: T
}

/** Ergebnis beim Löschen von Referenzdaten bzw. einer Stimme */
export interface ReferenceDeleteResult {
  files_deleted: number
  renders_deleted: number
  /** Produktionen, deren fertige Exporte diese Stimme noch enthalten (werden nicht automatisch gelöscht) */
  productions_affected?: { production_id: string; kind: string; exports: number }[]
  backup_note?: string
}
