/** Besetzungsabgleich: reine Hilfen ohne Komponenten (testbar). */
import type { BriefOrigin, CastingOverview, CastingPerson, CastingStatus, RoleOrigin } from '../../../api/types'
import type { Tone } from '../../../components/ui/Badge'

export const STATUS_TONE: Record<CastingStatus, Tone> = {
  role_missing: 'danger',
  voice_missing: 'warning',
  locked: 'danger',
  confirm: 'info',
  ready: 'success',
}

/** Reihenfolge in der Zusammenfassung: erst das, was zu tun ist. */
export const STATUS_ORDER: CastingStatus[] = ['role_missing', 'voice_missing', 'confirm', 'locked', 'ready']

const ORIGIN_LABEL: Record<Exclude<RoleOrigin, ''>, string> = {
  speaker: 'aus Sprechererkennung',
  manual: 'manuell angelegt',
  import: 'aus Manuskript-Import',
  bible: 'aus Serienbibel',
  outline: 'neu im Handlungsplan',
}

export function originLabel(p: Pick<CastingPerson, 'role_id' | 'role_origin' | 'key'>): string | null {
  if (!p.role_id) return p.key.startsWith('outline:') ? 'nur im Handlungsplan' : 'nur in der Serienbibel'
  return p.role_origin ? ORIGIN_LABEL[p.role_origin] : null
}

const BRIEF_LABEL: Record<Exclude<BriefOrigin, ''>, string> = {
  rules: 'aus Regeln',
  ai: 'von der Text-KI',
  manual: 'bearbeitet',
}

export function briefOriginLabel(origin: BriefOrigin): string | null {
  return origin ? BRIEF_LABEL[origin] : null
}

export function matchLabel(p: Pick<CastingPerson, 'bible_match' | 'bible_name' | 'name'>): string | null {
  // gleicher Name braucht keinen Hinweis – auch nicht bei ausdrücklicher Verknüpfung
  if (!p.bible_name || !p.bible_match || p.bible_name === p.name) return null
  if (p.bible_match === 'linked') return `verknüpft mit „${p.bible_name}“`
  if (p.bible_match === 'partial') return `Teilname von „${p.bible_name}“`
  return null
}

/** Kann für diese Person eine Stimme aus der Vorgabe entworfen werden? (wie `casting.design_targets`) */
export function canDesign(p: CastingPerson): boolean {
  // Rollen mit Hörproben bekommen eine Referenzstimme in der Rollenkarte
  if (!p.role_id || p.reference_required) return false
  const v = p.voice
  if (!v) return true
  return v.kind === 'design' && !v.locked && !v.confirmed
}

export function hasBrief(p: Pick<CastingPerson, 'brief'>): boolean {
  return p.brief.instruct.trim().length >= 5 && p.brief.sample.trim().length >= 5
}

/** Personen, die noch Arbeit brauchen – sichtbar und zuerst gelistet. */
export function needsWork(p: CastingPerson): boolean {
  return !p.ignored && p.status !== 'ready'
}

export function sortPersons(persons: CastingPerson[]): CastingPerson[] {
  const rank = (p: CastingPerson) => (p.ignored ? 9 : STATUS_ORDER.indexOf(p.status))
  // stabil: Reihenfolge des Servers (Rollen, Bibel, Handlungsplan) innerhalb eines Status beibehalten
  return persons
    .map((p, i) => ({ p, i }))
    .sort((a, b) => rank(a.p) - rank(b.p) || b.p.blocks - a.p.blocks || a.i - b.i)
    .map((x) => x.p)
}

/** Vorauswahl: alle offenen Personen ohne Rolle und alle Rollen, deren Stimme noch fehlt. */
export function defaultSelection(persons: CastingPerson[], existingOnly = false): Set<string> {
  return new Set(
    persons
      .filter((p) => !p.ignored && ((p.status === 'role_missing' && !existingOnly) || (p.status === 'voice_missing' && canDesign(p))))
      .map((p) => p.key),
  )
}

export interface SelectionPlan {
  /** Namen ohne Rolle, die als Rolle angelegt werden können (nur Bibel-Figuren). */
  createFromBible: string[]
  /** Namen aus dem Handlungsplan ohne Bibeleintrag – werden manuell angelegt. */
  createManual: string[]
  /** Rollen-IDs für Stimmvorgaben. */
  briefRoles: string[]
  /** Rollen-IDs für das Stimmdesign. */
  designRoles: string[]
}

/** `existingOnly`: Projekt lässt nur vorhandene Rollen zu – dann entstehen aus Bibel und Plan keine neuen. */
export function planSelection(persons: CastingPerson[], selected: Set<string>, existingOnly = false): SelectionPlan {
  const out: SelectionPlan = { createFromBible: [], createManual: [], briefRoles: [], designRoles: [] }
  for (const p of persons) {
    if (!selected.has(p.key) || p.ignored) continue
    if (!p.role_id) {
      if (existingOnly) continue
      if (p.bible_name) out.createFromBible.push(p.bible_name)
      else out.createManual.push(p.name)
      continue
    }
    out.briefRoles.push(p.role_id)
    if (canDesign(p)) out.designRoles.push(p.role_id)
  }
  return out
}

/** Kurztext für Hinweise in Skript und Bibel; leer, wenn alles besetzt ist. */
export function castingHint(ov: Pick<CastingOverview, 'summary'>): string {
  const s = ov.summary
  const parts: string[] = []
  if (s.role_missing) parts.push(`${s.role_missing} ${s.role_missing === 1 ? 'Person ohne Rolle' : 'Personen ohne Rolle'}`)
  if (s.voice_missing) parts.push(`${s.voice_missing} ${s.voice_missing === 1 ? 'Rolle ohne Stimme' : 'Rollen ohne Stimme'}`)
  if (s.confirm) parts.push(`${s.confirm} ${s.confirm === 1 ? 'Stimme' : 'Stimmen'} noch zu bestätigen`)
  if (s.locked) parts.push(`${s.locked} gesperrt`)
  return parts.join(' · ')
}

export function usageText(p: Pick<CastingPerson, 'blocks' | 'scenes'>): string {
  const parts: string[] = []
  if (p.blocks) parts.push(`${p.blocks} ${p.blocks === 1 ? 'Skriptblock' : 'Skriptblöcke'}`)
  if (p.scenes) parts.push(`${p.scenes} ${p.scenes === 1 ? 'Szene' : 'Szenen'} im Handlungsplan`)
  return parts.length ? parts.join(' · ') : 'kommt im aktuellen Skript nicht vor'
}

export function roleAnchor(roleId: string): string {
  return `rolle-${roleId}`
}
