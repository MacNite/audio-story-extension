import type { ScriptVersionDetail } from '../../../api/types'
import { plural } from '../../../lib/format'

export const SCRIPT_STATUS_LABEL = { draft: 'Entwurf', approved: 'Freigegeben', archived: 'Archiviert' } as const

/** Gründe, die eine Freigabe verhindern – dieselben Regeln prüft der Server. */
export function approvalBlockers(v: ScriptVersionDetail, roleNames: Map<string, string>): string[] {
  const out: string[] = []
  if (v.status !== 'draft') return out
  if (!v.blocks.length) out.push('Die Fassung enthält noch keinen Text.')
  const missing = Object.entries(v.stats.missing_casting)
  if (missing.length) {
    out.push(
      `Ohne Stimme: ${missing.map(([rid, n]) => `${roleNames.get(rid) ?? 'Ohne Rolle'} (${plural(n, 'Block', 'Blöcke')})`).join(', ')}`,
    )
  }
  const brackets = v.blocks.filter((b) => b.has_bracket_direction).length
  if (brackets) {
    out.push(
      `${plural(brackets, 'Block enthält', 'Blöcke enthalten')} Regie in Klammern im gesprochenen Text – bitte ins Regiefeld verschieben.`,
    )
  }
  const empty = v.blocks.filter((b) => !b.text.trim()).length
  if (empty) out.push(`${plural(empty, 'Block', 'Blöcke')} ohne gesprochenen Text.`)
  return out
}
