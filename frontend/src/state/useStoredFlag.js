import { useCallback, useState } from 'react';

/** A yes/no choice of the interface, remembered in the browser: [value, toggle()]. */
export function useStoredFlag(key, initial = false) {
  const [value, setValue] = useState(() => {
    try {
      const stored = localStorage.getItem(key);
      return stored === null ? initial : stored === 'true';
    } catch {
      return initial; // no storage (private mode)
    }
  });
  const toggle = useCallback(() => {
    setValue(!value);
    try {
      localStorage.setItem(key, String(!value));
    } catch {
      // private mode: the choice lasts until the tab closes
    }
  }, [key, value]);
  return [value, toggle];
}
