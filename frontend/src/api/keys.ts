/**
 * Query-Schlüssel. Alles Projektbezogene beginnt mit ['p', projectId], damit Live-Ereignisse
 * mit einem einzigen Präfix alle betroffenen Daten neu laden können.
 */
export const qk = {
  me: ['me'] as const,
  users: ['users'] as const,
  publicStatus: ['public-status'] as const,
  systemStatus: ['system-status'] as const,
  setup: ['setup'] as const,
  ttsEngines: ['tts-engines'] as const,
  projects: ['projects'] as const,
  globalJobs: ['jobs', 'global'] as const,

  project: (pid: string) => ['p', pid, 'project'] as const,
  steps: (pid: string) => ['p', pid, 'steps'] as const,
  jobs: (pid: string) => ['p', pid, 'jobs'] as const,
  job: (jobId: string) => ['job', jobId] as const,
  sources: (pid: string) => ['p', pid, 'sources'] as const,
  uploads: (pid: string) => ['p', pid, 'uploads'] as const,
  peaks: (sourceId: string) => ['peaks', sourceId] as const,
  regionPeaks: (sourceId: string, start: number, end: number) => ['region-peaks', sourceId, start, end] as const,
  transcript: (pid: string, sourceId: string, chapter: number | null) =>
    ['p', pid, 'transcript', sourceId, chapter] as const,
  transcriptAll: (pid: string, sourceId: string) => ['p', pid, 'transcript', sourceId] as const,
  boundary: (pid: string, sourceId: string) => ['p', pid, 'boundary', sourceId] as const,
  search: (pid: string, q: string) => ['p', pid, 'search', q] as const,
  speakers: (pid: string) => ['p', pid, 'speakers'] as const,
  // Liegen unter „speakers“, damit jede Änderung an Sprechern auch diese Ansichten erneuert
  speakerReview: (pid: string) => ['p', pid, 'speakers', 'review'] as const,
  speakerTimeline: (pid: string, sourceId: string) => ['p', pid, 'speakers', 'timeline', sourceId] as const,
  speakerEditor: (pid: string) => ['p', pid, 'speakers', 'editor'] as const,
  editorTimeline: (pid: string, sourceId: string) => ['p', pid, 'speakers', 'editor-timeline', sourceId] as const,
  editorWords: (pid: string, sourceId: string, revision: string, start: number, end: number) =>
    ['p', pid, 'speakers', 'editor-words', sourceId, revision, start, end] as const,
  /** Unveränderliche Audiodaten – außerhalb des Projektpräfixes, damit Änderungen sie nicht neu laden */
  detailPeaks: (sourceId: string, start: number, end: number) => ['detail-peaks', sourceId, start, end] as const,
  speakerCompare: (pid: string, a: string, b: string) => ['p', pid, 'speakers', 'compare', a, b] as const,
  diarizePreview: (pid: string, ids: string) => ['p', pid, 'speakers', 'preview', ids] as const,
  speakerSegments: (pid: string, speakerId: string) => ['p', pid, 'speaker-segments', speakerId] as const,
  voices: (pid: string) => ['p', pid, 'voices'] as const,
  casting: (pid: string) => ['p', pid, 'casting'] as const,
  bible: (pid: string) => ['p', pid, 'bible'] as const,
  scriptList: (pid: string) => ['p', pid, 'script'] as const,
  scriptVersion: (pid: string, vid: string) => ['p', pid, 'script-version', vid] as const,
  diff: (pid: string, a: string, b: string) => ['p', pid, 'diff', a, b] as const,
  assets: (pid: string) => ['p', pid, 'assets'] as const,
  plan: (pid: string, vid: string | null) => ['p', pid, 'plan', vid] as const,
  productions: (pid: string) => ['p', pid, 'productions'] as const,
  production: (pid: string, prodId: string) => ['p', pid, 'production', prodId] as const,
}
