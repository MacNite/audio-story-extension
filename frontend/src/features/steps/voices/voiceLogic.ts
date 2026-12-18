import type { ReferenceDeleteResult } from '../../../api/types'

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** Was beim Löschen von Referenzdaten passiert – für Dialog und Ergebnis-Hinweis (Schritt 4). */
export const REFERENCE_DELETE_SCOPE =
  'Gelöscht werden das Referenzaudio aller Versionen dieser Stimme, bei Referenzstimmen auch der Referenztext, alle damit erzeugten Sätze und Testsätze sowie die Vorhörproben des Projekts. Die Originalquellen bleiben erhalten.'

export const DELETE_LIMITS =
  'Fertige Exporte in Schritt 6 werden nicht automatisch gelöscht. Bereits erstellte Sicherungen enthalten die Daten weiterhin.'

/** Zusammenfassung nach dem Löschen: entfernte Dateien, betroffene Exporte, Hinweis auf Sicherungen. */
export function describeDeletion(r: ReferenceDeleteResult): string {
  const parts = [`${plural(r.files_deleted, 'Datei', 'Dateien')}, ${plural(r.renders_deleted, 'Synthese', 'Synthesen')} entfernt.`]
  const affected = (r.productions_affected ?? []).filter((p) => p.exports > 0)
  if (affected.length) {
    const exports = affected.reduce((n, p) => n + p.exports, 0)
    parts.push(
      `${plural(exports, 'fertiger Export enthält', 'fertige Exporte enthalten')} diese Stimme noch – bei Bedarf in Schritt 6 löschen.`,
    )
  }
  if (r.backup_note) parts.push(r.backup_note)
  return parts.join(' ')
}
