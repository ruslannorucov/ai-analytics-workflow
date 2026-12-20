import { useCallback, useState } from 'react';

const KEY = 'dataset';

function stored() {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null; // no storage (private mode, tests)
  }
}

/**
 * The dataset new questions are asked about, remembered in the browser.
 * Returns [selected dataset or null while the list loads, select(id)].
 * An id the server no longer offers falls back to the server's default.
 */
export function useDataset(datasets) {
  const [id, setId] = useState(stored);
  const select = useCallback((value) => {
    try {
      localStorage.setItem(KEY, value);
    } catch {
      // private mode: the choice lasts until the tab closes
    }
    setId(value);
  }, []);
  const items = datasets?.items ?? [];
  const selected = items.find((d) => d.id === id) ?? items.find((d) => d.id === datasets?.default) ?? null;
  return [selected, select];
}
