/** Beschriftungen und Hilfen der Text-KI-Einrichtung (ohne Komponenten). */
import { useQuery } from '@tanstack/react-query'
import { textaiApi, textaiKeys, type Profile, type UsageGroup } from '../../api/textai'

export const LEVEL_LABEL: Record<number, string> = {
  0: 'Keine Projektdaten',
  1: 'Geprüfte Zusammenfassungen und Schreibvorgaben',
  2: 'Genehmigte Transkriptausschnitte',
}

export function profileOptionLabel(p: Profile): string {
  return `${p.name} · ${p.locality === 'external' ? 'extern' : 'lokal'}${p.enabled ? '' : ' (deaktiviert)'}`
}

export function costCell(g: Pick<UsageGroup, 'locality' | 'cost' | 'currency' | 'cost_unknown' | 'estimated'>): string {
  if (g.locality === 'local') return 'lokal, keine API-Gebühr'
  const parts: string[] = []
  if (g.cost !== null && g.currency) parts.push(`${g.cost} ${g.currency}`)
  else if (g.cost !== null && g.cost !== '0') parts.push(`${g.cost} (Währung unbekannt)`)
  if (g.estimated) parts.push(`${g.estimated}× geschätzt`)
  if (g.cost_unknown) parts.push(`${g.cost_unknown}× Kosten unbekannt`)
  return parts.join(' · ') || 'Kosten unbekannt'
}

export function useTextAIOverview() {
  return useQuery({ queryKey: textaiKeys.overview, queryFn: textaiApi.overview })
}

