import { useCallback, useState } from 'react';

/** Light (default) or dark, remembered in the browser. The CSS reads <html data-theme>. */
export function useTheme() {
  const [theme, setThemeState] = useState(() => document.documentElement.dataset.theme || 'light');
  const setTheme = useCallback((value) => {
    document.documentElement.dataset.theme = value;
    try {
      localStorage.setItem('theme', value);
    } catch {
      // private mode: the choice lasts until the tab closes
    }
    setThemeState(value);
  }, []);
  return [theme, setTheme];
}
