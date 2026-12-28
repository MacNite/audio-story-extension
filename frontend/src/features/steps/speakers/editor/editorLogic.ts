import type {
  AssignChange,
  AssignPart,
  AssignResult,
  Role,
  Speaker,
  SpeakerMode,
  SpeakerTimelineData,
  TimedWord,
  TimelineSegment,
} from '../../../../api/types'

/* ------------------------------------------------------------------ Zeit */

/** HH:MM:SS.mmm – nur Anzeige; gerechnet wird immer mit den ungerundeten Sekunden. */
export function formatTimecode(seconds: number): string {
  const ms = Math.max(0, Math.round((Number.isFinite(seconds) ? seconds : 0) * 1000))
  const p = (n: number, w = 2) => String(n).padStart(w, '0')
  return `${p(Math.floor(ms / 3_600_000))}:${p(Math.floor(ms / 60_000) % 60)}:${p(Math.floor(ms / 1000) % 60)}.${p(ms % 1000, 3)}`
}

/** Breiteste Zeichenfläche, die alle Browser noch darstellen (Firefox ≈ 17 Mio. Pixel). */
const MAX_WIDTH = 15_000_000
/** Größte sinnvolle Auflösung in Pixeln je Sekunde (einzelne Laute erkennbar). */
const MAX_PPS = 400

/** Zoomstufen als Vielfache der Gesamtansicht: 1, 2, 4 … bis zur höchsten Auflösung. */
export function maxZoom(duration: number, width: number): number {
  const fit = width / duration
  const top = Math.min(MAX_PPS, MAX_WIDTH / duration)
  return top <= fit ? 1 : 2 ** Math.ceil(Math.log2(top / fit) - 1e-9)
}

/** Neuer Scrollwert, damit die Zeit `t` nach dem Zoomen an derselben Bildschirmstelle bleibt. */
export function anchoredScroll(t: number, offsetPx: number, pps: number): number {
  return Math.max(0, t * pps - offsetPx)
}

export function tickStep(pps: number): number {
  return [0.1, 0.2, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1200, 1800].find((s) => s * pps >= 86) ?? 3600
}

/** Ausschnitt der Detail-Wellenform: feste Raster, damit beim Scrollen der Zwischenspeicher greift. */
export function peakWindow(from: number, to: number, duration: number): [number, number] | null {
  const span = to - from
  if (span > 280) return null // darüber genügt die vorberechnete Übersicht
  const size = Math.max(5, 2 ** Math.ceil(Math.log2(Math.max(1, span)))) * 2
  const step = size / 4
  const start = Math.max(0, Math.floor(from / step) * step)
  const end = Math.min(duration, start + size)
  return end > start && end >= Math.min(to, duration) - 0.001 ? [start, end] : null
}

/** Höchster Ausschlag je Pixelspalte. `peaks` deckt [start, end] gleichmäßig ab. */
export function columnPeaks(peaks: number[], start: number, end: number, from: number, pps: number, columns: number): Float32Array {
  const out = new Float32Array(columns)
  const per = peaks.length / (end - start)
  if (!peaks.length || !Number.isFinite(per)) return out
  for (let x = 0; x < columns; x++) {
    const t = from + x / pps
    if (t < start || t >= end) continue
    const a = Math.floor((t - start) * per)
    const b = Math.max(a + 1, Math.ceil((t + 1 / pps - start) * per))
    let m = 0
    for (let i = a; i < b && i < peaks.length; i++) m = Math.max(m, peaks[i])
    out[x] = m
  }
  return out
}

/** Schmalster noch erkennbarer Block in Pixeln. */
export const MIN_BLOCK = 3

/**
 * In der Gesamtansicht langer Folgen liegen viele Abschnitte auf demselben Pixel. Gezeichnet wird je Spalte nur
 * einer – ausgewählte immer, offene bevorzugt, damit Lücken in der Zuordnung sichtbar bleiben.
 */
export function thin(segs: TimelineSegment[], pps: number, keep: (s: TimelineSegment) => boolean, prefer: (s: TimelineSegment) => boolean): TimelineSegment[] {
  if (segs.length < 400) return segs
  const out: TimelineSegment[] = []
  let column = -1
  let settled = false
  for (const s of segs) {
    if ((s.end - s.start) * pps >= MIN_BLOCK * 2) {
      out.push(s)
      column = -1
      continue
    }
    const c = Math.floor((s.start * pps) / MIN_BLOCK)
    if (keep(s)) {
      out.push(s)
      column = c
      settled = true
      continue
    }
    const wanted = prefer(s)
    if (c !== column) {
      out.push(s)
      column = c
      settled = wanted
    } else if (wanted && !settled) {
      out[out.length - 1] = s
      settled = true
    }
  }
  return out
}

/* ------------------------------------------------------------------ Rollen und Status */

export interface Cast {
  speakers: Map<string, Speaker>
  roles: Map<string, Role>
  /** Sprecher → in Frage kommende Rollen (bestätigte vor vorgeschlagenen, wie auf dem Server) */
  rolesOf: Map<string, Role[]>
  /** Rolle → verknüpfte Sprecher */
  speakersOf: Map<string, Speaker[]>
}

export function buildCast(speakers: Speaker[], roles: Role[]): Cast {
  const byId = new Map(speakers.map((s) => [s.id, s]))
  const rolesOf = new Map<string, Role[]>()
  const speakersOf = new Map<string, Speaker[]>()
  for (const s of speakers) {
    const linked = roles.filter((r) => r.speaker_ids.includes(s.id))
    const firm = linked.filter((r) => r.confirmed)
    rolesOf.set(s.id, firm.length ? firm : linked)
  }
  for (const r of roles) speakersOf.set(r.id, r.speaker_ids.flatMap((id) => byId.get(id) ?? []))
  return { speakers: byId, roles: new Map(roles.map((r) => [r.id, r])), rolesOf, speakersOf }
}

/** Wirksame Rolle: am Abschnitt gespeichert, sonst die einzige Rolle des Sprechers. Nie geraten. */
export function roleOf(s: TimelineSegment, cast: Cast): Role | null {
  if (s.role_id) return cast.roles.get(s.role_id) ?? null
  if (s.role_manual || !s.speaker_id) return null
  const c = cast.rolesOf.get(s.speaker_id) ?? []
  return c.length === 1 ? c[0] : null
}

export const speakerOf = (s: TimelineSegment, cast: Cast) => (s.speaker_id ? (cast.speakers.get(s.speaker_id) ?? null) : null)

export function isOpen(s: TimelineSegment, cast: Cast): boolean {
  return !speakerOf(s, cast) || !roleOf(s, cast)
}

export type EditorFilter = 'all' | 'no_speaker' | 'no_role' | 'unsure' | 'auto'

export const FILTERS: { value: EditorFilter; label: string }[] = [
  { value: 'all', label: 'Alle' },
  { value: 'no_speaker', label: 'Ohne Sprecher' },
  { value: 'no_role', label: 'Ohne Rolle' },
  { value: 'unsure', label: 'Unsicher/Überlappung' },
  { value: 'auto', label: 'Automatisch' },
]

export function matches(s: TimelineSegment, filter: EditorFilter, cast: Cast): boolean {
  if (filter === 'no_speaker') return !speakerOf(s, cast)
  if (filter === 'no_role') return !roleOf(s, cast)
  if (filter === 'unsure') return s.uncertain || s.overlap
  if (filter === 'auto') return !!s.speaker_id && !s.manual
  return true
}

/** Ziel von „nächste offene Stelle“: Ohne Filter zählt, was offen ist, sonst der Filter. */
export function isTarget(s: TimelineSegment, filter: EditorFilter, cast: Cast): boolean {
  return filter === 'all' ? isOpen(s, cast) : matches(s, filter, cast)
}

/** Nächster Treffer ab `index` in Richtung `dir` (ohne den Ausgangspunkt); -1, wenn keiner mehr kommt. */
export function findFrom<T>(items: T[], index: number, dir: 1 | -1, test: (x: T) => boolean): number {
  for (let i = index + dir; i >= 0 && i < items.length; i += dir) if (test(items[i])) return i
  return -1
}

export function statusText(s: TimelineSegment, cast: Cast): string {
  const flags = [
    s.speaker_id ? (s.manual ? 'von Hand' : 'automatisch') : s.manual ? 'bewusst leer' : null,
    s.uncertain && 'unsicher',
    s.overlap && 'gleichzeitige Sprache',
  ].filter(Boolean)
  const who = speakerOf(s, cast)?.name ?? 'kein Sprecher'
  const role = roleOf(s, cast)?.name ?? 'keine Rolle'
  return `${who}, ${role}${flags.length ? ` (${flags.join(', ')})` : ''}`
}

/* ------------------------------------------------------------------ Auswahl */

export type Snap = 'segment' | 'word'

export interface Resolved {
  /** Tatsächlich ausgewählte Zeit (eingerastet) */
  start: number
  end: number
  segmentIds: string[]
  parts: AssignPart[]
  /** Angeschnittene Abschnitte ohne zuverlässige Wortzeiten: Textstelle und Zeit muss der Nutzer bestätigen. */
  pending: { id: string; from?: number; to?: number }[]
}

/** Kleinster Rest, der als eigener Abschnitt bestehen darf (wie auf dem Server). */
const EDGE = 0.05

/** Zeitbereich → ganze Abschnitte. Zählt, was überwiegend im Bereich liegt oder ihn überwiegend füllt. */
export function resolveSegments(segs: TimelineSegment[], a: number, b: number): Resolved {
  const hit = segs.filter((s) => {
    const both = Math.min(s.end, b) - Math.max(s.start, a)
    return both > 0 && (both >= (s.end - s.start) / 2 || both >= (b - a) / 2)
  })
  if (!hit.length) return { start: a, end: b, segmentIds: [], parts: [], pending: [] }
  return {
    start: Math.min(...hit.map((s) => s.start)),
    end: Math.max(...hit.map((s) => s.end)),
    segmentIds: hit.map((s) => s.id),
    parts: [],
    pending: [],
  }
}

/** Abschnitte, die der Bereich nur teilweise abdeckt (höchstens die am Rand). */
export function cutSegments(segs: TimelineSegment[], a: number, b: number): TimelineSegment[] {
  return segs.filter((s) => s.end > a && s.start < b && (s.start < a - EDGE || s.end > b + EDGE))
}

/** Zeitbereich → Wortgrenzen. Ein Wort gehört dazu, wenn seine Mitte im Bereich liegt. */
export function resolveWords(segs: TimelineSegment[], a: number, b: number, words: Record<string, TimedWord[]>): Resolved {
  const out: Resolved = { start: Infinity, end: -Infinity, segmentIds: [], parts: [], pending: [] }
  const grow = (s: number, e: number) => {
    out.start = Math.min(out.start, s)
    out.end = Math.max(out.end, e)
  }
  for (const s of segs) {
    if (s.end <= a || s.start >= b) continue
    const cutLeft = s.start < a - EDGE
    const cutRight = s.end > b + EDGE
    if (!cutLeft && !cutRight) {
      out.segmentIds.push(s.id)
      grow(s.start, s.end)
      continue
    }
    const w = words[s.id]
    if (!w?.length) {
      out.pending.push({ id: s.id, ...(cutLeft ? { from: a } : {}), ...(cutRight ? { to: b } : {}) })
      grow(Math.max(s.start, a), Math.min(s.end, b))
      continue
    }
    const inside = (x: TimedWord) => (x[1] + x[2]) / 2 >= a && (x[1] + x[2]) / 2 <= b
    const first = w.findIndex(inside)
    if (first < 0) continue
    let last = first
    while (last + 1 < w.length && inside(w[last + 1])) last++
    if (first === 0 && last === w.length - 1) {
      out.segmentIds.push(s.id)
      grow(s.start, s.end)
      continue
    }
    out.parts.push({
      segment_id: s.id,
      ...(first > 0 ? { from_char: w[first][3] } : {}),
      ...(last < w.length - 1 ? { to_char: w[last][4] } : {}),
    })
    grow(first > 0 ? w[first][1] : s.start, last < w.length - 1 ? w[last][2] : s.end)
  }
  return out.end < 0 ? { ...out, start: a, end: b } : out
}

/** Zeichen als Codepunkte – der Server zählt ebenso (Emoji = ein Zeichen). */
export const codePoints = (text: string) => [...text].length

/** Textmarkierung auf ganze Wörter erweitern; null, wenn kein Wort berührt ist. */
export function snapText(text: string, a: number, b: number): [number, number] | null {
  let i = Math.min(a, b)
  let j = Math.max(a, b)
  while (i < j && /\s/.test(text[i])) i++
  while (j > i && /\s/.test(text[j - 1])) j--
  if (i >= j) return null
  while (i > 0 && !/\s/.test(text[i - 1])) i--
  while (j < text.length && !/\s/.test(text[j])) j++
  return [i, j]
}

/** Textausschnitt eines Teils (Codepunkte → Zeichenkette). */
export function partText(text: string, p: Pick<AssignPart, 'from_char' | 'to_char'>): string {
  return [...text].slice(p.from_char ?? 0, p.to_char).join('').trim()
}

/** Hörbereiche einer Markierung: direkt benachbarte Abschnitte samt Pause, alles andere getrennt. */
export function playRangesOf(segs: TimelineSegment[], chosen: Set<string>): [number, number][] {
  const out: [number, number][] = []
  let prev = -2
  segs.forEach((s, i) => {
    if (!chosen.has(s.id)) return
    const last = out.at(-1)
    if (last && prev === i - 1) last[1] = Math.max(last[1], s.end)
    else out.push([s.start, s.end])
    prev = i
  })
  return out
}

/** Alles zwischen Anker und Ziel (Umschalt+Klick, Umschalt+Pfeil). */
export function between(segs: TimelineSegment[], a: string | null, b: string): string[] {
  const i = segs.findIndex((s) => s.id === a)
  const j = segs.findIndex((s) => s.id === b)
  if (j < 0) return []
  return i < 0 ? [b] : segs.slice(Math.min(i, j), Math.max(i, j) + 1).map((s) => s.id)
}

/* ------------------------------------------------------------------ Zuordnen */

/** Schnellzuordnung: verknüpfte Paare und Sprecher ohne Rolle. */
export interface Quick {
  key: string
  label: string
  color: string
  speaker: AssignChange
  role: AssignChange
}

export function quickChoices(speakers: Speaker[], cast: Cast, mode: SpeakerMode): Quick[] {
  return speakers.flatMap((s): Quick[] => {
    const speaker: AssignChange = { action: 'assign', id: s.id }
    const roles = cast.rolesOf.get(s.id) ?? []
    if (!roles.length) return [{ key: s.id, label: s.name, color: s.color, speaker, role: { action: 'keep' } }]
    return roles.map((r) => ({
      key: `${s.id}:${r.id}`,
      label: r.name === s.name ? s.name : `${s.name} / ${r.name}`,
      color: mode === 'one_to_one' ? s.color : r.color,
      speaker,
      role: { action: 'assign', id: r.id },
    }))
  })
}

/** Serverantwort in die geladene Zeitleiste übernehmen: geänderte Abschnitte ersetzen, neue einsortieren. */
export function applyResult(data: SpeakerTimelineData, r: Pick<AssignResult, 'segments' | 'revision'>): SpeakerTimelineData {
  const fresh = new Map(r.segments.map((s) => [s.id, s]))
  const kept = data.segments.map((s) => {
    const n = fresh.get(s.id)
    fresh.delete(s.id)
    return n ?? s
  })
  const segments = fresh.size ? [...kept, ...fresh.values()].sort((a, b) => a.start - b.start || a.end - b.end) : kept
  return { ...data, revision: r.revision, segments }
}
