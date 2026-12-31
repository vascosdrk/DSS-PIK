import { useState, useEffect, useCallback } from 'react';

export const THEME_STORAGE_KEY = 'dsspik_theme';
export const THEME_NORDIC_SLATE = 'nordic-slate';
export const THEME_LIGHT = 'light';
const THEME_EVENT_NAME = 'dsspik-theme-change';

export function normalizeTheme(value) {
  return value === THEME_LIGHT ? THEME_LIGHT : THEME_NORDIC_SLATE;
}

export function getStoredTheme() {
  if (typeof window === 'undefined') return THEME_NORDIC_SLATE;
  try {
    const attr = document.documentElement?.getAttribute('data-theme');
    const saved = window.localStorage?.getItem(THEME_STORAGE_KEY);
    if (saved === THEME_LIGHT || saved === THEME_NORDIC_SLATE) {
      return saved;
    }
    if (attr === THEME_LIGHT || attr === THEME_NORDIC_SLATE) {
      return attr;
    }
  } catch {
    // Ignore storage access errors in restricted browsers
  }
  return THEME_NORDIC_SLATE;
}

export function applyTheme(nextTheme, { persist = true } = {}) {
  const resolved = normalizeTheme(nextTheme);
  if (typeof document !== 'undefined') {
    document.documentElement.setAttribute('data-theme', resolved);
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) {
      meta.setAttribute('content', resolved === THEME_NORDIC_SLATE ? 'dark' : 'light');
    }
  }
  if (persist && typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, resolved);
    } catch {
      // Ignore quota/privacy storage errors
    }
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(THEME_EVENT_NAME, { detail: resolved }));
  }
  return resolved;
}

export function useTheme() {
  const [theme, setThemeState] = useState(() => getStoredTheme());

  useEffect(() => {
    const current = getStoredTheme();
    applyTheme(current, { persist: false });
    setThemeState(current);

    const handleCustom = (ev) => {
      if (ev?.detail) {
        setThemeState(normalizeTheme(ev.detail));
      }
    };

    const handleStorage = (ev) => {
      if (ev.key === THEME_STORAGE_KEY) {
        const next = normalizeTheme(ev.newValue);
        applyTheme(next, { persist: false });
        setThemeState(next);
      }
    };

    window.addEventListener(THEME_EVENT_NAME, handleCustom);
    window.addEventListener('storage', handleStorage);
    return () => {
      window.removeEventListener(THEME_EVENT_NAME, handleCustom);
      window.removeEventListener('storage', handleStorage);
    };
  }, []);

  const setTheme = useCallback((nextTheme) => {
    const resolved = applyTheme(nextTheme, { persist: true });
    setThemeState(resolved);
  }, []);

  const toggleTheme = useCallback(() => {
    setThemeState((prev) => {
      const next = prev === THEME_NORDIC_SLATE ? THEME_LIGHT : THEME_NORDIC_SLATE;
      applyTheme(next, { persist: true });
      return next;
    });
  }, []);

  return {
    theme,
    isNordicSlate: theme === THEME_NORDIC_SLATE,
    setTheme,
    toggleTheme,
  };
}
