/** Formatierungen für Zeiten, Größen und Datumsangaben (deutsch). */

const nf1 = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 1 })
const nf0 = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 0 })

/** Abspielposition: m:ss bzw. h:mm:ss. Negative/ungültige Werte werden 0:00. */
export function formatClock(seconds: number | null | undefined): string {
  const s = Number.isFinite(seconds) && (seconds as number) > 0 ? Math.floor(seconds as number) : 0
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const mm = h > 0 ? String(m).padStart(2, '0') : String(m)
  return `${h > 0 ? `${h}:` : ''}${mm}:${String(sec).padStart(2, '0')}`
}

/** Zeitstempel mit Zehntelsekunden, z. B. für Hörproben: 1:02,4 */
export function formatPrecise(seconds: number | null | undefined): string {
  const v = Number.isFinite(seconds) && (seconds as number) > 0 ? (seconds as number) : 0
  const whole = Math.floor(v)
  const tenth = Math.floor((v - whole) * 10 + 1e-6)
  return `${formatClock(whole)},${tenth}`
}

/** Dauer in Worten: „1 Std. 5 Min.“, „4 Min. 12 Sek.“, „12 Sek.“ */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return 'unbekannt'
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  if (h > 0) return `${h} Std.${m ? ` ${m} Min.` : ''}`
  if (m > 0) return `${m} Min.${sec ? ` ${sec} Sek.` : ''}`
  return `${sec} Sek.`
}

/** Bytes mit deutscher Dezimalschreibweise (SI-Einheiten wie im Dateimanager). */
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return '–'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = Math.max(0, bytes)
  let i = 0
  while (v >= 1000 && i < units.length - 1) {
    v /= 1000
    i++
  }
  return `${i === 0 ? nf0.format(v) : nf1.format(v)} ${units[i]}`
}

/** Übertragungsrate, z. B. „3,4 MB/s“ */
export function formatRate(bytesPerSecond: number | null | undefined): string {
  if (!bytesPerSecond || !Number.isFinite(bytesPerSecond) || bytesPerSecond <= 0) return '–'
  return `${formatBytes(bytesPerSecond)}/s`
}

const dateFmt = new Intl.DateTimeFormat('de-DE', { dateStyle: 'medium', timeStyle: 'short' })
const dayFmt = new Intl.DateTimeFormat('de-DE', { dateStyle: 'medium' })

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '–'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '–' : dateFmt.format(d)
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '–'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '–' : dayFmt.format(d)
}

/** Relative Zeitangabe („vor 5 Min.“) für Listen. */
export function formatRelative(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '–'
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return '–'
  const diff = Math.round((now - t) / 1000)
  if (diff < 45) return 'gerade eben'
  if (diff < 3600) return `vor ${Math.round(diff / 60)} Min.`
  if (diff < 86400) return `vor ${Math.round(diff / 3600)} Std.`
  if (diff < 86400 * 7) {
    const d = Math.round(diff / 86400)
    return `vor ${d} ${d === 1 ? 'Tag' : 'Tagen'}`
  }
  return formatDate(iso)
}

/** Fortschritt in Prozent (0–100), robust gegen 0/undefined. */
export function percent(done: number | null | undefined, total: number | null | undefined): number {
  if (!total || !Number.isFinite(total) || total <= 0 || done == null || !Number.isFinite(done)) return 0
  return Math.max(0, Math.min(100, (done / total) * 100))
}

export function formatPercent(value: number): string {
  return `${nf0.format(value)} %`
}

export function formatNumber(n: number | null | undefined, digits = 0): string {
  if (n == null || !Number.isFinite(n)) return '–'
  return new Intl.NumberFormat('de-DE', { maximumFractionDigits: digits }).format(n)
}

/** „1 Quelle“ / „2 Quellen“ */
export function plural(n: number, one: string, many: string): string {
  return `${formatNumber(n)} ${n === 1 ? one : many}`
}

/** Restzeit nur anzeigen, wenn der Server sie geliefert hat. */
export function formatEta(eta: number | null | undefined): string | null {
  if (eta == null || !Number.isFinite(eta) || eta < 0) return null
  if (eta < 60) return `noch ca. ${Math.max(1, Math.round(eta))} Sek.`
  return `noch ca. ${formatDuration(eta)}`
}

/** Kurzform einer Prüfsumme (erste 12 Zeichen). */
export function shortHash(hash: string | null | undefined): string {
  return hash ? `${hash.slice(0, 12)}…` : '–'
}

/** Text in typografische deutsche Anführungszeichen setzen. */
export function quote(text: string): string {
  return `„${text}“`
}

/**
 * Zeitangabe einlesen: „83,5“, „83.5“, „1:23,5“ oder „1:02:03“. Gibt `null` bei ungültiger Eingabe zurück.
 */
export function parseClock(input: string): number | null {
  const raw = input.trim().replace(',', '.')
  if (!raw) return null
  const parts = raw.split(':')
  if (parts.length > 3 || parts.some((p) => p === '' || !/^\d+(\.\d+)?$/.test(p))) return null
  let total = 0
  for (const p of parts) total = total * 60 + Number(p)
  return Number.isFinite(total) ? total : null
}

/** Stichworte vom Server als Fließtext: jedes mit Satzzeichen am Ende. */
export function sentences(parts: string[]): string {
  return parts.map((p) => (/[.!?]$/.test(p) ? p : `${p}.`)).join(' ')
}
