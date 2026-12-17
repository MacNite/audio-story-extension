import type { ProductionPlan } from '../../../api/types'
import { formatDuration, formatNumber } from '../../../lib/format'

/** Laufzeitschätzung in Worte fassen – nur aus gemessenen Werten. */
export function describeEstimate(plan: ProductionPlan): string {
  const e = plan.estimate
  if (!e) return 'Keine Schätzung möglich.'
  const parts = [`${formatNumber(e.sentences)} Sätze`, `ca. ${formatDuration(e.audio_seconds)} Audio`]
  if (e.cached) parts.push(`${formatNumber(e.cached)} bereits im Cache`)
  if (e.compute_seconds == null) parts.push('Rechenzeit unbekannt (erst Probesynthese messen)')
  else parts.push(`Rechenzeit ca. ${formatDuration(e.compute_seconds + (e.mix_seconds ?? 0))}`)
  return parts.join(' · ')
}
