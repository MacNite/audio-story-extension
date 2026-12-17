import { AudioLines, FileText, Clapperboard, Mic2, PenLine, UsersRound, type LucideIcon } from 'lucide-react'

export interface StepDef {
  n: number
  key: string
  title: string
  short: string
  icon: LucideIcon
}

export const STEP_DEFS: StepDef[] = [
  { n: 1, key: 'quellen', title: 'Quellen', short: 'Hörbücher hochladen und prüfen', icon: AudioLines },
  { n: 2, key: 'transkript', title: 'Transkript', short: 'Text prüfen und korrigieren', icon: FileText },
  { n: 3, key: 'sprecher', title: 'Sprecher & Hörproben', short: 'Stimmen, Figuren und Proben', icon: UsersRound },
  { n: 4, key: 'stimmen', title: 'Stimmenstudio', short: 'Ausgabestimmen gestalten', icon: Mic2 },
  { n: 5, key: 'skript', title: 'Skript', short: 'Fortsetzung schreiben', icon: PenLine },
  { n: 6, key: 'produktion', title: 'Produktion', short: 'Hörbuch erzeugen und exportieren', icon: Clapperboard },
]

export function stepPath(projectId: string, n: number, search?: string): string {
  return `/projekte/${projectId}/schritt/${n}${search ? `?${search}` : ''}`
}
