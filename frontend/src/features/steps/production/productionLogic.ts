import type { ProductionPlan, ProductionSummary } from '../../../api/types'
import { formatDuration, formatNumber, plural } from '../../../lib/format'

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

/** Welche Audioressourcen stecken in einer Produktion oder Vorschau? Leer, wenn es nichts zu sagen gibt. */
export function describeResources(r: ProductionSummary['resources']): string {
  if (!r) return ''
  if (r.skipped) return 'ausdrücklich ohne zusätzliche Audioressourcen'
  const outside = r.outside ? `; ${plural(r.outside, 'weitere liegt', 'weitere liegen')} außerhalb des Ausschnitts` : ''
  if (!r.count) return outside && `ohne zusätzliche Audioressourcen${outside}`
  return `mit ${plural(r.count, 'Einspielung', 'Einspielungen')} (${r.titles.join(', ')})${outside}`
}
