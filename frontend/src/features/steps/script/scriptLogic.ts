import type { RolePolicySummary, ScriptVersionDetail } from '../../../api/types'
import { plural } from '../../../lib/format'
import type { SaveSnapshot } from '../../../lib/saveCoordinator'

export const SCRIPT_STATUS_LABEL = { draft: 'Entwurf', approved: 'Freigegeben', archived: 'Archiviert' } as const

/** Gründe, die eine Freigabe verhindern – dieselben Regeln prüft der Server. */
export function approvalBlockers(v: ScriptVersionDetail, roleNames: Map<string, string>): string[] {
  // Gleiche Regeln wie der Server (services/script.approval_problems). Blockbezogene Prüfungen laufen auf
  // dem aktuellen Stand im Browser, die Besetzung kommt aus den Server-Statistiken.
  const out: string[] = []
  if (v.status !== 'draft') return out
  if (!v.blocks.some((b) => b.text.trim())) out.push('Die Fassung enthält noch keinen gesprochenen Text.')
  const missing = missingCasting(v, roleNames)
  if (missing.length) {
    out.push(`Ohne Stimme: ${missing.map((m) => `${m.name} (${plural(m.blocks, 'Block', 'Blöcke')})`).join(', ')}`)
  }
  const brackets = v.blocks.filter((b) => b.has_bracket_direction).length
  if (brackets) {
    out.push(
      `${plural(brackets, 'Block enthält', 'Blöcke enthalten')} Regie in Klammern im gesprochenen Text – bitte in die Regie-Notiz verschieben.`,
    )
  }
  // Leer heißt: weder Text noch Geräusch, Musik oder Pause (reine Geräusch-/Pausenblöcke sind erlaubt)
  const empty = v.blocks.filter(
    (b) => !b.has_bracket_direction && !b.text.trim() && !(b.sfx?.length || b.music || b.pause_ms),
  ).length
  if (empty) out.push(`${plural(empty, 'Block', 'Blöcke')} ohne Inhalt.`)
  // „Nur vorhandene Rollen“: Konflikte kennt nur der Server
  for (const p of v.approval_problems ?? []) if (p.reason === 'role_conflict' && !out.includes(p.message)) out.push(p.message)
  return out
}

/** Rollen ohne bestätigte Stimme – bevorzugt mit Rollen-ID, sonst nach Rollenname (ältere Server). */
export function missingCasting(v: ScriptVersionDetail, roleNames: Map<string, string>): { name: string; blocks: number }[] {
  if (v.stats.missing_casting_roles) {
    return v.stats.missing_casting_roles.map((m) => ({
      name: (m.role_id && roleNames.get(m.role_id)) || m.name || 'Ohne Rolle',
      blocks: m.blocks,
    }))
  }
  return Object.entries(v.stats.missing_casting).map(([name, blocks]) => ({ name, blocks }))
}

/** Speicherschlüssel, die zur Skriptfassung gehören (Blöcke, Reihenfolge, Kapitel, Handlungsplan, Titel). */
const SCRIPT_SAVE_PREFIXES = ['block:', 'move:', 'chapter:', 'outline:', 'version-title:', 'version-roles:', 'cues:script:'] as const

export function isScriptSaveKey(key: string): boolean {
  return SCRIPT_SAVE_PREFIXES.some((p) => key.startsWith(p))
}

export interface SaveBlocker {
  /** `failed`: Freigabe gesperrt, bis der Fehler behoben ist; `pending`: Freigabe wartet auf das Speichern */
  kind: 'failed' | 'pending'
  message: string
  hint: string
}

/** Hindert der Speicherstand die Freigabe? Fehlgeschlagene Skript-Speicherungen sperren sie. */
export function saveApprovalBlocker(s: Pick<SaveSnapshot, 'errors' | 'running' | 'queued'>): SaveBlocker | null {
  const failed = Object.entries(s.errors).filter(([key]) => isScriptSaveKey(key))
  if (failed.length) {
    const first = failed[0][1]
    return {
      kind: 'failed',
      message: 'Ungespeicherte Änderungen – bitte Fehler beheben.',
      hint: `${plural(failed.length, 'Änderung konnte', 'Änderungen konnten')} nicht gespeichert werden (${first.message}). Speichere erneut oder korrigiere die Eingabe – erst danach kann das Skript freigegeben werden.`,
    }
  }
  if (s.running > 0 || s.queued > 0) {
    return {
      kind: 'pending',
      message: 'Ungespeicherte Änderungen – bitte warten.',
      hint: 'Deine letzten Änderungen werden noch gespeichert. Die Freigabe wartet darauf.',
    }
  }
  return null
}

/**
 * Rollenauswahl einer Fassung gegen die zulässigen Rollen. Keine Auswahl heißt „alle“; Namen, die es nicht (mehr)
 * als zulässige Rolle gibt, werden gemeldet statt still weggelassen.
 */
export function versionRoles(
  policy: Pick<RolePolicySummary, 'allowed'>,
  wanted: string[] | undefined,
): { selected: string[]; dropped: string[]; all: boolean } {
  const names = policy.allowed.map((r) => r.name)
  if (!wanted?.length) return { selected: names, dropped: [], all: true }
  const norm = (s: string) => s.trim().toLocaleLowerCase('de')
  const want = new Set(wanted.map(norm))
  const have = new Set(names.map(norm))
  const selected = names.filter((n) => want.has(norm(n)))
  return { selected, dropped: wanted.filter((n) => !have.has(norm(n))), all: selected.length === names.length }
}
