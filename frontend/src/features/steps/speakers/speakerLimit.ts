/** Eingabe der Höchstzahl erkannter Sprecher je Quelle: ganze Zahl zwischen 1 und der Obergrenze. */
export function parseSpeakerLimit(raw: string, upper: number): number | null {
  if (!/^\s*\d+\s*$/.test(raw)) return null
  const n = Number(raw)
  return n >= 1 && n <= upper ? n : null
}

/** Ergebnis der Sprecheranalyse: wie viele Kleinstgruppen wegen der Höchstzahl zugeordnet wurden. */
export function limitSummary(result: Record<string, unknown> | null | undefined): { limit: number; merged: number } | null {
  const merged = Number(result?.merged_by_limit ?? 0)
  const limit = Number(result?.max_speakers ?? 0)
  return merged > 0 && limit > 0 ? { limit, merged } : null
}
