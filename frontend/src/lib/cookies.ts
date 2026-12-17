/** Liest ein (nicht HttpOnly) Cookie. */
export function readCookie(name: string, source: string = typeof document !== 'undefined' ? document.cookie : ''): string | null {
  for (const part of source.split(';')) {
    const idx = part.indexOf('=')
    if (idx < 0) continue
    const key = part.slice(0, idx).trim()
    if (key === name) {
      const raw = part.slice(idx + 1).trim()
      try {
        return decodeURIComponent(raw)
      } catch {
        return raw
      }
    }
  }
  return null
}
