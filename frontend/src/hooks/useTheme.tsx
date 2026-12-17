import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { THEME_KEY, applyTheme, initialTheme, type Theme } from '../lib/theme'

interface ThemeCtx {
  theme: Theme
  setTheme: (t: Theme) => void
  toggle: () => void
}

const Ctx = createContext<ThemeCtx | null>(null)

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => initialTheme())
  useEffect(() => applyTheme(theme), [theme])
  useEffect(() => {
    // Systemwechsel nur übernehmen, wenn nichts gespeichert ist
    const mql = window.matchMedia?.('(prefers-color-scheme: light)')
    if (!mql) return
    const onChange = () => {
      try {
        if (!localStorage.getItem(THEME_KEY)) setThemeState(mql.matches ? 'light' : 'dark')
      } catch {
        // ignorieren
      }
    }
    mql.addEventListener?.('change', onChange)
    return () => mql.removeEventListener?.('change', onChange)
  }, [])
  const setTheme = useCallback((t: Theme) => {
    try {
      localStorage.setItem(THEME_KEY, t)
    } catch {
      // ignorieren
    }
    setThemeState(t)
  }, [])
  const value = useMemo(
    () => ({ theme, setTheme, toggle: () => setTheme(theme === 'dark' ? 'light' : 'dark') }),
    [theme, setTheme],
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useTheme(): ThemeCtx {
  const v = useContext(Ctx)
  if (!v) throw new Error('ThemeProvider fehlt')
  return v
}
