export type Theme = 'dark' | 'light'
export const THEME_KEY = 'hoerwerk:theme'

/** Gespeicherte Wahl, sonst Systemeinstellung, sonst dunkel. */
export function initialTheme(
  storage: Pick<Storage, 'getItem'> | null = typeof localStorage !== 'undefined' ? localStorage : null,
  mql: ((q: string) => { matches: boolean }) | null = typeof window !== 'undefined' && window.matchMedia
    ? (q) => window.matchMedia(q)
    : null,
): Theme {
  try {
    const saved = storage?.getItem(THEME_KEY)
    if (saved === 'dark' || saved === 'light') return saved
  } catch {
    // privater Modus o. Ä.
  }
  if (mql?.('(prefers-color-scheme: light)').matches) return 'light'
  return 'dark'
}

export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement): void {
  root.classList.toggle('dark', theme === 'dark')
  root.style.colorScheme = theme
}
