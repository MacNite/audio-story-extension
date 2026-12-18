/** Soundstudio: Beschriftungen und reine Hilfsfunktionen (ohne Komponenten, gut testbar). */
import type {
  Anchor,
  Automation,
  ChapterOverview,
  EventState,
  EventType,
  LaneId,
  Occurrence,
  PlanStatus,
  PreviewTrack,
  Priority,
  Problems,
  Reverb,
  SceneOverview,
  SecretSource,
  SoundEvent,
  SoundMode,
} from '../../../api/sound'
import type { Tone } from '../../../components/ui/Badge'

export const EVENT_TYPE_LABEL: Record<EventType, string> = {
  effect: 'Geräusch',
  foley: 'Foley',
  ambience: 'Atmosphäre',
  transition: 'Übergang',
  music: 'Musik',
  silence: 'Stille',
}

export const ANCHOR_LABEL: Record<Anchor, string> = {
  before_block: 'vor dem Block',
  block_start: 'mit Blockbeginn',
  during_block: 'während des Blocks',
  after_block: 'nach dem Block',
  sentence_start: 'mit Satzbeginn',
  sentence_end: 'nach dem Satz',
  scene_start: 'mit Szenenbeginn',
  scene_end: 'zum Szenenende',
  absolute: 'absolute Zeit',
}

export const STATE_LABEL: Record<EventState, string> = {
  open: 'Offen',
  candidates: 'Vorschläge',
  assigned: 'Zugewiesen',
  missing: 'Nichts gefunden',
  skipped: 'Übersprungen',
  discarded: 'Verworfen',
}

export const STATE_TONE: Record<EventState, Tone> = {
  open: 'neutral',
  candidates: 'info',
  assigned: 'success',
  missing: 'warning',
  skipped: 'neutral',
  discarded: 'neutral',
}

export const OCCURRENCE_LABEL: Record<Occurrence, string> = {
  once: 'einmalig',
  recurring: 'wiederkehrend',
  continuous: 'durchgehend',
}

export const PRIORITY_LABEL: Record<Priority, string> = {
  required: 'erforderlich',
  normal: 'normal',
  optional: 'optional',
}

export const REVERB_LABEL: Record<Reverb, string> = {
  none: 'kein Hall',
  room: 'Raum',
  hall: 'Halle',
  outdoor: 'Draußen',
}

export const AUTOMATION_LABEL: Record<Automation, string> = {
  manual: 'Manuell',
  assisted: 'Unterstützt',
  automatic: 'Automatisch',
}

export const AUTOMATION_HELP: Record<Automation, string> = {
  manual: 'Du planst und wählst jedes Geräusch selbst. Die KI schlägt nur auf Anforderung vor.',
  assisted: 'Die KI plant und sucht, du wählst die Geräusche aus. Nichts wird ohne dich übernommen.',
  automatic:
    'Die KI plant, sucht und übernimmt sicher passende Geräusche (ab der Mindestkonfidenz und nur mit zulässiger Lizenz). Freigeben musst du weiterhin selbst.',
}

export const MODE_HELP: Record<SoundMode, string> = {
  local: 'Nur die lokale Bibliothek. Keine Online-Zugriffe.',
  hybrid: 'Zuerst die lokale Bibliothek, Online-Anbieter nur bei fehlenden oder schwachen Treffern.',
  online: 'Lokale Bibliothek und Online-Anbieter werden gemeinsam durchsucht.',
}

export const PLAN_STATUS_LABEL: Record<PlanStatus, string> = {
  draft: 'Entwurf',
  reviewed: 'Geprüft',
  approved: 'Freigegeben',
  archived: 'Archiviert',
}

export const PLAN_STATUS_TONE: Record<PlanStatus, Tone> = {
  draft: 'info',
  reviewed: 'accent',
  approved: 'success',
  archived: 'neutral',
}

export const LANE_LABEL: Record<LaneId, string> = {
  narrator: 'Erzähler',
  voices: 'Figuren',
  fx: 'Geräusche',
  amb: 'Atmosphäre',
  mus: 'Musik',
}

/** Vorschau-Spur je Zeitleisten-Spur (für Mute/Solo über die Stems der Szenenvorschau). */
export const LANE_TRACK: Record<LaneId, PreviewTrack> = {
  narrator: 'erzaehler',
  voices: 'figuren',
  fx: 'geraeusche',
  amb: 'atmosphaere',
  mus: 'musik',
}

export const LANES: LaneId[] = ['narrator', 'voices', 'fx', 'amb', 'mus']

export function laneOf(type: EventType): LaneId {
  if (type === 'ambience' || type === 'silence') return 'amb'
  if (type === 'music') return 'mus'
  return 'fx'
}

export function secretSourceLabel(src: SecretSource): string {
  switch (src) {
    case 'datei':
      return 'aus Datei (Secret)'
    case 'umgebung':
      return 'aus Umgebungsvariable'
    case 'verschluesselt':
      return 'verschlüsselt gespeichert'
    case 'gesperrt':
      return 'gespeichert, aber nicht entschlüsselbar (Hauptschlüssel geändert?)'
    default:
      return 'nicht hinterlegt'
  }
}

/** Lizenz-Farbe: frei (CC0/PD) grün, Namensnennung blau, NC/unbekannt Warnung. */
export function licenseTone(code: string): Tone {
  if (code === 'cc0' || code === 'pdm' || code === 'own') return 'success'
  if (code.includes('nc') || code === 'unknown' || code === 'other') return 'warning'
  return 'info'
}

export function eventTitle(ev: Pick<SoundEvent, 'description' | 'query_en'>): string {
  return ev.description.trim() || ev.query_en.trim() || 'Ereignis'
}

export function confidenceLabel(c: number): string {
  return `${Math.round(Math.max(0, Math.min(1, c)) * 100)} %`
}

/** ms → „1,2 s“ bzw. „1:05,0“. */
export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return '–'
  const neg = ms < 0
  const s = Math.abs(ms) / 1000
  const txt = s < 60 ? `${s.toFixed(1).replace('.', ',')} s` : `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, '0').replace('.', ',')}`
  return neg ? `−${txt}` : txt
}

/** Sekunden → „0:12,3“ (Zeitleiste). */
export function formatClock(s: number): string {
  const v = Math.max(0, s)
  return `${Math.floor(v / 60)}:${(v % 60).toFixed(1).padStart(4, '0').replace('.', ',')}`
}

export function formatDb(db: number): string {
  return `${db > 0 ? '+' : db < 0 ? '−' : ''}${Math.abs(db).toFixed(1).replace('.', ',')} dB`
}

export function formatPan(pan: number): string {
  if (Math.abs(pan) < 0.05) return 'Mitte'
  return `${Math.round(Math.abs(pan) * 100)} % ${pan < 0 ? 'links' : 'rechts'}`
}

// ----------------------------------------------------------------------------- Gruppierung
export interface SceneGroup {
  key: string
  chapterTitle: string
  chapterSid: string
  label: string
  scene: SceneOverview
  events: SoundEvent[]
}

/** Ereignisse nach Szenen (in Skriptreihenfolge); Ereignisse ohne gültigen Block landen in „Ohne Anker“. */
export function groupByScene(
  chapters: ChapterOverview[],
  events: SoundEvent[],
  opts: { showDiscarded?: boolean } = {},
): { groups: SceneGroup[]; orphans: SoundEvent[] } {
  const blockScene = new Map<string, string>()
  const groups: SceneGroup[] = []
  for (const c of chapters) {
    c.scenes.forEach((sc, i) => {
      for (const b of sc.blocks) blockScene.set(b.sid, sc.key)
      groups.push({
        key: sc.key,
        chapterTitle: c.title,
        chapterSid: c.chapter_sid,
        label: sceneLabel(c.title, sc.scene_id, i),
        scene: sc,
        events: [],
      })
    })
  }
  const byKey = new Map(groups.map((g) => [g.key, g]))
  const orphans: SoundEvent[] = []
  const visible = events.filter((e) => opts.showDiscarded || e.state !== 'discarded')
  for (const e of visible) {
    const key = e.block_sid ? blockScene.get(e.block_sid) : undefined
    const g = key ? byKey.get(key) : undefined
    if (g) g.events.push(e)
    else orphans.push(e)
  }
  const blockOrder = new Map<string, number>()
  let i = 0
  for (const c of chapters) for (const sc of c.scenes) for (const b of sc.blocks) blockOrder.set(b.sid, i++)
  for (const g of groups) {
    g.events.sort(
      (a, b) =>
        (blockOrder.get(a.block_sid ?? '') ?? 0) - (blockOrder.get(b.block_sid ?? '') ?? 0) || a.position - b.position,
    )
  }
  return { groups, orphans }
}

export function sceneLabel(chapterTitle: string, sceneId: string, index: number): string {
  const scene = sceneId ? `Szene ${sceneId}` : `Abschnitt ${index + 1}`
  return `${chapterTitle || 'Kapitel'} · ${scene}`
}

/** Blocknummer innerhalb der Szene (B1, B2 …) – wie im Prompt an die KI. */
export function blockNumber(scene: SceneOverview, sid: string | null): string {
  if (!sid) return '–'
  const i = scene.blocks.findIndex((b) => b.sid === sid)
  return i >= 0 ? `B${i + 1}` : '?'
}

// ----------------------------------------------------------------------------- Zeitleiste
export function timeToX(t: number, pxPerSecond: number): number {
  return Math.round(t * pxPerSecond * 10) / 10
}

export function xToTime(x: number, pxPerSecond: number): number {
  return pxPerSecond > 0 ? x / pxPerSecond : 0
}

/** Raster der Zeitleiste: sinnvolle Abstände je Zoomstufe. */
export function tickStep(pxPerSecond: number): number {
  for (const s of [0.5, 1, 2, 5, 10, 15, 30, 60]) if (s * pxPerSecond >= 60) return s
  return 120
}

export const OFFSET_LIMITS = { min: -60_000, max: 600_000 }

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

/**
 * Verschieben per Ziehen: ändert den Versatz zum Anker (bzw. die absolute Zeit) – die Verankerung am
 * Skriptblock bleibt erhalten. Auf 10 ms gerundet und auf die Servergrenzen begrenzt.
 */
export function moveByDrag(
  ev: Pick<SoundEvent, 'anchor' | 'offset_ms' | 'absolute_ms'>,
  dxSeconds: number,
): { offset_ms?: number; absolute_ms?: number } {
  const d = Math.round((dxSeconds * 1000) / 10) * 10
  if (ev.anchor === 'absolute') return { absolute_ms: clamp((ev.absolute_ms ?? 0) + d, 0, 86_400_000) }
  return { offset_ms: clamp(ev.offset_ms + d, OFFSET_LIMITS.min, OFFSET_LIMITS.max) }
}

/**
 * Linken Rand ziehen: Anfang abschneiden, Inhalt bleibt zeitlich an seinem Platz
 * (Schnittanfang und Versatz wachsen gemeinsam).
 */
export function trimStartByDrag(
  ev: Pick<SoundEvent, 'anchor' | 'offset_ms' | 'absolute_ms' | 'trim_start_ms' | 'trim_end_ms'>,
  dxSeconds: number,
): { trim_start_ms: number; offset_ms?: number; absolute_ms?: number } {
  let d = Math.round((dxSeconds * 1000) / 10) * 10
  const maxTrim = ev.trim_end_ms !== null ? ev.trim_end_ms - 100 : 1_800_000
  const next = clamp(ev.trim_start_ms + d, 0, Math.max(0, maxTrim))
  d = next - ev.trim_start_ms
  return { trim_start_ms: next, ...moveByDrag(ev, d / 1000) }
}

/** Rechten Rand ziehen: gewünschte Dauer setzen (mindestens 0,1 s). */
export function durationByDrag(currentSeconds: number, dxSeconds: number): { duration_ms: number } {
  return { duration_ms: clamp(Math.round(((currentSeconds + dxSeconds) * 1000) / 10) * 10, 100, 1_800_000) }
}

/** Mute/Solo: Solo hat Vorrang (wie am Mischpult). */
export function isAudible(lane: LaneId, muted: ReadonlySet<LaneId>, solo: ReadonlySet<LaneId>): boolean {
  if (solo.size > 0) return solo.has(lane)
  return !muted.has(lane)
}

export function toggleIn<T>(set: ReadonlySet<T>, v: T): Set<T> {
  const next = new Set(set)
  if (next.has(v)) next.delete(v)
  else next.add(v)
  return next
}

// ----------------------------------------------------------------------------- Freigabe
export interface ApprovalState {
  canApprove: boolean
  needsSkipConfirm: boolean
  blockingCount: number
  unresolvedCount: number
}

/**
 * Freigabe ist nur ohne blockierende Probleme möglich. Offene, nicht erforderliche Ereignisse können
 * nur nach ausdrücklicher Bestätigung übersprungen werden.
 */
export function approvalState(p: Problems | undefined, planStale: number): ApprovalState {
  const blocking = p?.blocking.length ?? 0
  const unresolved = p?.unresolved.length ?? 0
  return {
    canApprove: !!p && blocking === 0 && planStale === 0,
    needsSkipConfirm: unresolved > 0,
    blockingCount: blocking + planStale,
    unresolvedCount: unresolved,
  }
}

/** Zusammenfassung „Wo und warum ausgewichen wurde“ aus dem Suchprotokoll. */
export function fallbackSummary(ev: Pick<SoundEvent, 'search_log'>): string | null {
  const summary = [...ev.search_log].reverse().find((l) => l.provider === 'summary')
  if (!summary) return null
  const used = summary.used ? providerLabel(summary.used) : null
  if (summary.fallback && used) return `Ausweichen auf ${used}: ${summary.fallback}`
  if (used) return `Gefunden über ${used}`
  return summary.fallback ? `Keine Treffer: ${summary.fallback}` : null
}

export function providerLabel(p: string): string {
  return ({ local: 'Lokale Bibliothek', freesound: 'Freesound', openverse: 'Openverse', upload: 'Eigener Upload' } as Record<string, string>)[p] ?? p
}

/** Anteil erledigter Szenen für die Fortschrittsanzeige der Automatik. */
export function analysisProgress(chapters: ChapterOverview[]): { done: number; total: number } {
  let done = 0
  let total = 0
  for (const c of chapters)
    for (const s of c.scenes) {
      total += 1
      if (s.analyzed) done += 1
    }
  return { done, total }
}

export function countBy<T extends string>(events: SoundEvent[], f: (e: SoundEvent) => T): Partial<Record<T, number>> {
  const out: Partial<Record<T, number>> = {}
  for (const e of events) {
    const k = f(e)
    out[k] = (out[k] ?? 0) + 1
  }
  return out
}
