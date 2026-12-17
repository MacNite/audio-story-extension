import type { CatalogModel } from '../../api/types'

/** Pflichtmodelle, die noch fehlen – Vorauswahl für den Download. */
export function missingRequired(models: CatalogModel[]): string[] {
  return models.filter((m) => m.required && !m.installed).map((m) => m.key)
}
