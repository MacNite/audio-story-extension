import type { AssignChange, SpeakerMode } from '../../../../api/types'
import type { Cast } from './editorLogic'

/** '' = unverändert, 'clear' = leeren, 'new' = anlegen, sonst eine ID */
export interface AssignForm {
  speaker: string
  speakerName: string
  role: string
  roleName: string
  narrator: boolean
}

export const EMPTY_FORM: AssignForm = { speaker: '', speakerName: '', role: '', roleName: '', narrator: false }

export interface Built {
  speaker: AssignChange
  role: AssignChange
  link: boolean
  /** null = kann so abgeschickt werden */
  problem: string | null
}

const KEEP: AssignChange = { action: 'keep' }

/** Eingaben → eindeutige Änderung je Dimension. Im 1:1-Modus steuert `speaker` die gemeinsame Auswahl. */
export function buildChanges(f: AssignForm, mode: SpeakerMode, cast: Cast): Built {
  const kind = f.narrator ? 'narrator' : 'character'
  const name = f.speakerName.trim()
  if (mode === 'one_to_one') {
    const bad = (problem: string): Built => ({ speaker: KEEP, role: KEEP, link: false, problem })
    if (!f.speaker) return bad('Wähle, wer spricht.')
    if (f.speaker === 'new') {
      if (!name) return bad('Gib einen Namen ein.')
      return { speaker: { action: 'create', name }, role: { action: 'create', name, kind }, link: true, problem: null }
    }
    if (f.speaker.startsWith('r:')) {
      const id = f.speaker.slice(2)
      const role: AssignChange = { action: 'assign', id }
      if (f.role === 'new') return { speaker: { action: 'create', name: cast.roles.get(id)?.name ?? '' }, role, link: true, problem: null }
      if (!f.role) return bad('Wähle den Sprecher zu dieser Rolle.')
      return { speaker: { action: 'assign', id: f.role }, role, link: true, problem: null }
    }
    const speaker: AssignChange = { action: 'assign', id: f.speaker }
    const known = cast.rolesOf.get(f.speaker) ?? []
    if (known.length) return { speaker, role: KEEP, link: true, problem: null }
    if (f.role === 'new')
      return { speaker, role: { action: 'create', name: cast.speakers.get(f.speaker)?.name ?? '', kind }, link: true, problem: null }
    // Ohne Partner bleibt die Rolle offen – das ist erlaubt und wird angezeigt
    return { speaker, role: f.role ? { action: 'assign', id: f.role } : KEEP, link: true, problem: null }
  }
  const one = (pick: string, text: string, create: AssignChange): AssignChange | null =>
    pick === '' ? KEEP : pick === 'clear' ? { action: 'clear' } : pick === 'new' ? (text ? create : null) : { action: 'assign', id: pick }
  const roleName = f.roleName.trim()
  const speaker = one(f.speaker, name, { action: 'create', name })
  const role = one(f.role, roleName, { action: 'create', name: roleName, kind })
  if (!speaker || !role) return { speaker: speaker ?? KEEP, role: role ?? KEEP, link: false, problem: 'Gib einen Namen ein.' }
  const problem = speaker.action === 'keep' && role.action === 'keep' ? 'Wähle einen Sprecher oder eine Rolle.' : null
  // Wer eine der beiden Seiten neu anlegt und beide wählt, will sie verbinden – die Schaltfläche sagt das auch
  const both = [speaker, role].every((c) => c.action === 'create' || c.action === 'assign')
  return { speaker, role, link: both && (speaker.action === 'create' || role.action === 'create'), problem }
}
