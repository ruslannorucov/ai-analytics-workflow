import { useCallback, useState } from 'react';

// Width of the right panel (Workflow / SQL / Report) on a desktop, in pixels.
// The person sets it by dragging the panel's left edge; the browser remembers it.
export const PANEL_DEFAULT_WIDTH = 460;
export const PANEL_MIN_WIDTH = 340;
export const CHAT_MIN_WIDTH = 360; // the chat never gets narrower than this (same value in styles.css)

const STORAGE_KEY = 'panelWidth';

function storedWidth() {
  try {
    const value = Number(localStorage.getItem(STORAGE_KEY));
    return Number.isFinite(value) && value >= PANEL_MIN_WIDTH ? value : PANEL_DEFAULT_WIDTH;
  } catch {
    return PANEL_DEFAULT_WIDTH; // no storage (private mode)
  }
}

export function usePanelWidth() {
  const [width, setWidthState] = useState(storedWidth);
  const setWidth = useCallback((value) => {
    const next = Math.round(Math.max(PANEL_MIN_WIDTH, value));
    try {
      localStorage.setItem(STORAGE_KEY, String(next));
    } catch {
      // private mode: the width lasts until the tab closes
    }
    setWidthState(next);
  }, []);
  return [width, setWidth];
}
