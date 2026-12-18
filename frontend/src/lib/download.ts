/**
 * Download-Link für eine Hörprobe aus der App.
 *
 * Alle Medien-URLs der API kennen `?download=1`: Der Server liefert die Datei dann als Anhang mit einem
 * eigenen Dateinamen aus. Inhalte (z. B. Skripttext) gehören nie in die URL – nur dieser Schalter.
 */
export function downloadUrl(url: string | null | undefined, explicit?: string | null): string | null {
  if (explicit) return explicit
  if (!url || !url.startsWith('/api/')) return null
  const [path, hash] = url.split('#', 2)
  if (/[?&]download=(1|true)\b/.test(path)) return url
  const joined = `${path}${path.includes('?') ? '&' : '?'}download=1`
  return hash ? `${joined}#${hash}` : joined
}
