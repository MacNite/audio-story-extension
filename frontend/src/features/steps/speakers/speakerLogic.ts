import type { DiarizeDefault, DiarizePreset, DiarizePresetInfo, EvidenceKind, ReviewItem, ReviewKind, Role, Speaker, TimelineSegment } from '../../../api/types'

/** Erwartete Stimmenzahl: leer = keine Angabe (0), sonst ganze Zahl; ungültig → null. */
export function parseExpected(raw: string, upper = 50): number | null {
  const t = raw.trim()
  if (!t) return 0
  if (!/^\d+$/.test(t)) return null
  const n = Number(t)
  return n >= 1 && n <= upper ? n : null
}

/**
 * Vorauswahl: Projektwert, sonst das auf dem Server eingestellte Modell – ein Update oder ein zusätzlich
 * geladenes Modell ändert die Wahl nicht von selbst. Nur wenn das Modell fehlt, wird eine installierte Stufe
 * vorgeschlagen. null = Servermodell ohne eigene Stufe (oder nichts installiert).
 */
export function defaultPreset(
  current: DiarizePreset | null,
  server: DiarizeDefault | null,
  presets: DiarizePresetInfo[],
): DiarizePreset | null {
  const ok = (k: string | null | undefined) => presets.some((p) => p.key === k && p.installed)
  if (current && ok(current)) return current
  if (!current && server?.installed) return server.preset
  if (server?.preset && ok(server.preset)) return server.preset
  if (ok('balanced')) return 'balanced'
  return presets.find((p) => p.installed)?.key ?? null
}

export const REVIEW_LABEL: Record<ReviewKind, string> = {
  mixed: 'Zwei Personen in einem Sprecher?',
  duplicate: 'Doppelt erkannt?',
  cross: 'Gleiche Stimme in mehreren Folgen?',
  weak: 'Wenig Vergleichsmaterial',
  open: 'Offene Abschnitte',
}

export const EVIDENCE_LABEL: Record<EvidenceKind, string> = {
  self: 'stellt sich selbst vor',
  narration: 'erzählt in der dritten Person',
  addressed: 'wird angesprochen',
  quoted: 'Name nur im Zitat',
  mentioned: 'Name wird nur erwähnt',
  speech: 'kein direkter Beleg',
}

/** Sicherheit als Einstufung statt Prozentzahl: Es ist kein Wahrscheinlichkeitswert. */
export function supportLabel(confidence: number | null): { label: string; tone: 'success' | 'info' | 'warning' } {
  if (confidence != null && confidence >= 0.7) return { label: 'gut belegt', tone: 'success' }
  if (confidence != null && confidence >= 0.5) return { label: 'teilweise belegt', tone: 'info' }
  return { label: 'schwach belegt', tone: 'warning' }
}

const GENERIC = /^Sprecher\s+\S+$/i

/** Ziel beim Zusammenführen: selbst vergebener Name vor automatischem, dann mehr Sprechzeit. */
export function mergeTarget(a: Speaker, b: Speaker): [Speaker, Speaker] {
  const own = (s: Speaker) => Number(s.verified) * 2 + Number(!GENERIC.test(s.name))
  const d = own(a) - own(b) || a.speech_seconds - b.speech_seconds
  return d >= 0 ? [a, b] : [b, a]
}

/** Offene Entscheidungen, die Hörer sofort bemerken würden (für die Startansicht). */
export function urgentCount(items: ReviewItem[]): number {
  return items.filter((x) => x.kind !== 'open' && x.kind !== 'weak' && (x.status ?? 'pending') === 'pending').length
}

export function rolesOf(roles: Role[], speakerId: string): Role[] {
  return roles.filter((r) => r.speaker_ids.includes(speakerId))
}

/** Indexbereich der sichtbaren Abschnitte (nach Anfang sortiert; lange Abschnitte davor zählen mit). */
export function visibleRange(segs: Pick<TimelineSegment, 'start' | 'end'>[], from: number, to: number): [number, number] {
  let lo = 0
  let hi = segs.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (segs[mid].start < to) lo = mid + 1
    else hi = mid
  }
  let first = 0
  while (first < lo && segs[first].end < from) first++
  return [first, lo]
}

/** Alle Abschnitte zwischen Anker und Ziel in derselben Spur (Umschalt+Klick). */
export function rangeSelect(segs: TimelineSegment[], anchorId: string, targetId: string): string[] {
  const i = segs.findIndex((s) => s.id === anchorId)
  const j = segs.findIndex((s) => s.id === targetId)
  if (i < 0 || j < 0) return j < 0 ? [] : [targetId]
  const lane = segs[j].speaker_id
  return segs.slice(Math.min(i, j), Math.max(i, j) + 1).filter((s) => s.speaker_id === lane).map((s) => s.id)
}

/** Kurzfassung einer Sprecherauswahl für den eingeklappten Zustand. */
export function speakerSummary(names: string[]): string {
  if (!names.length) return 'Keine Sprecher zugeordnet'
  return names.length === 1 ? names[0] : `${names[0]} · +${names.length - 1}`
}

/** Alle Suchwörter müssen im Namen oder in der Quelle vorkommen. */
export function filterSpeakers<T extends { name: string; source_name: string }>(speakers: T[], query: string): T[] {
  const words = query.toLocaleLowerCase('de').split(/\s+/).filter(Boolean)
  return words.length
    ? speakers.filter((s) => {
        const hay = `${s.name} ${s.source_name}`.toLocaleLowerCase('de')
        return words.every((w) => hay.includes(w))
      })
    : speakers
}
