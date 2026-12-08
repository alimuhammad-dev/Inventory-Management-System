import { useCallback, useEffect, useState } from 'react'

type Theme = 'light' | 'dark'

const THEME_STORAGE_KEY = 'inventoryos.theme'

function isTheme(value: string | null): value is Theme {
  return value === 'light' || value === 'dark'
}

function resolveTheme(): Theme {
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY)
    if (isTheme(stored)) {
      return stored
    }
  } catch {
    // storage unavailable — follow the system preference
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

/**
 * Light/dark theme (design §2.1.5): follows prefers-color-scheme until the
 * user toggles explicitly; the choice persists in localStorage (a UI
 * preference, never a credential). index.html applies the class pre-paint;
 * this hook owns it afterwards.
 */
export function useTheme() {
  const [theme, setThemeState] = useState<Theme>(resolveTheme)

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark')
  }, [theme])

  // While no explicit choice is stored, keep following system changes.
  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = (event: MediaQueryListEvent) => {
      try {
        if (isTheme(localStorage.getItem(THEME_STORAGE_KEY))) {
          return
        }
      } catch {
        // storage unavailable — keep following the system
      }
      setThemeState(event.matches ? 'dark' : 'light')
    }
    media.addEventListener('change', onChange)
    return () => media.removeEventListener('change', onChange)
  }, [])

  const setTheme = useCallback((next: Theme) => {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, next)
    } catch {
      // storage unavailable — the choice stays session-scoped
    }
    setThemeState(next)
  }, [])

  const toggleTheme = useCallback(() => {
    setTheme(theme === 'dark' ? 'light' : 'dark')
  }, [setTheme, theme])

  return { theme, setTheme, toggleTheme }
}