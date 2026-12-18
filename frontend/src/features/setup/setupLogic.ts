import type { CatalogModel } from '../../api/types'

/** Pflichtmodelle, die noch fehlen – Vorauswahl für den Download. */
export function missingRequired(models: CatalogModel[]): string[] {
  return models.filter((m) => m.required && !m.installed).map((m) => m.key)
}

export type SetupTab = 'system' | 'ki-anbieter' | 'ki-aufgaben' | 'ki-verbrauch' | 'soundstudio'

export const SETUP_TABS: { id: SetupTab; label: string }[] = [
  { id: 'system', label: 'System und Modelle' },
  { id: 'ki-anbieter', label: 'KI-Anbieter' },
  { id: 'ki-aufgaben', label: 'Aufgabenzuordnung' },
  { id: 'ki-verbrauch', label: 'Verbrauch und Preise' },
  { id: 'soundstudio', label: 'Soundstudio' },
]

/** Bereich aus dem URL-Anker (#ki-anbieter …), damit Abhilfe-Links direkt dorthin führen. */
export function tabFromHash(hash: string): SetupTab {
  const h = hash.replace(/^#/, '')
  return (SETUP_TABS.find((t) => t.id === h)?.id ?? 'system') as SetupTab
}
