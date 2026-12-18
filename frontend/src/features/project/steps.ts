import { AudioLines, Clapperboard, FileText, Mic2, PenLine, UsersRound, Waves, type LucideIcon } from 'lucide-react'

export interface StepDef {
  n: number
  key: string
  title: string
  short: string
  icon: LucideIcon
  /** Optionaler Schritt (blockiert nichts, wenn er aus ist). */
  optional?: boolean
}

export const STEP_DEFS: StepDef[] = [
  { n: 1, key: 'quellen', title: 'Quellen', short: 'Hörbücher hochladen und prüfen', icon: AudioLines },
  { n: 2, key: 'transkript', title: 'Transkript', short: 'Text prüfen und korrigieren', icon: FileText },
  { n: 3, key: 'sprecher', title: 'Sprecher & Hörproben', short: 'Stimmen, Figuren und Proben', icon: UsersRound },
  { n: 4, key: 'stimmen', title: 'Stimmenstudio', short: 'Ausgabestimmen gestalten', icon: Mic2 },
  { n: 5, key: 'skript', title: 'Skript', short: 'Fortsetzung schreiben', icon: PenLine },
  { n: 6, key: 'soundstudio', title: 'Soundstudio', short: 'Geräusche, Atmosphäre und Musik', icon: Waves, optional: true },
  { n: 7, key: 'produktion', title: 'Produktion', short: 'Hörbuch erzeugen und exportieren', icon: Clapperboard },
]

export const STEP_COUNT = STEP_DEFS.length
export const SOUND_STEP = 6
export const PRODUCTION_STEP = 7

/**
 * Adresse eines Schritts. Schritte werden über ihren Schlüssel adressiert (z. B. `…/schritt/produktion`),
 * damit Lesezeichen stabil bleiben, wenn Schritte hinzukommen.
 */
export function stepPath(projectId: string, n: number, search?: string): string {
  const key = STEP_DEFS.find((s) => s.n === n)?.key ?? STEP_DEFS[0].key
  return `/projekte/${projectId}/schritt/${key}${search ? `?${search}` : ''}`
}

/**
 * Schritt aus der URL. Schlüssel haben Vorrang; Zahlen stammen aus dem Altformat mit sechs Schritten
 * (1–5 unverändert, 6 war die Produktion) und werden umgeleitet. `null` = unbekannt.
 */
export function parseStepParam(param: string | undefined): { n: number; legacy: boolean } | null {
  const v = (param ?? '').trim().toLowerCase()
  const byKey = STEP_DEFS.find((s) => s.key === v)
  if (byKey) return { n: byKey.n, legacy: false }
  if (!/^\d{1,2}$/.test(v)) return null
  const num = Number.parseInt(v, 10)
  if (num >= 1 && num <= 5) return { n: num, legacy: true }
  if (num === 6 || num === 7) return { n: PRODUCTION_STEP, legacy: true }
  return null
}

export function stepDef(n: number): StepDef {
  return STEP_DEFS.find((s) => s.n === n) ?? STEP_DEFS[0]
}

/** Nächster Schritt nach dem Skript: Soundstudio nur, wenn es für das Projekt eingeschaltet ist. */
export function stepAfterScript(soundEnabled: boolean): number {
  return soundEnabled ? SOUND_STEP : PRODUCTION_STEP
}
