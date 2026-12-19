import { useRef } from 'react';

import { PANEL_DEFAULT_WIDTH, PANEL_MIN_WIDTH } from '../state/usePanelWidth';

const KEY_STEP = 32;

const clamp = (value, min, max) => Math.min(Math.max(value, min), Math.max(min, max));

/**
 * The panel's left edge: drag it to make the panel wider or narrower.
 *
 * While the pointer moves, only the panel's CSS variable --panel-w changes (no React
 * render), so dragging stays smooth even with the workflow graph open. React state
 * (and the browser's memory) gets the final width when the pointer is released.
 * Keyboard: Left/Right arrows. Double-click: back to the default width.
 */
export default function PanelResizer({ width, onResize, getMaxWidth }) {
  const drag = useRef(null);

  const onPointerDown = (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId); // keep receiving moves outside the thin handle
    const panel = handle.parentElement;
    const startWidth = panel.offsetWidth; // what is on screen (a small window can squeeze the panel)
    drag.current = { startX: event.clientX, startWidth, width: startWidth, max: getMaxWidth(startWidth), panel };
    document.body.classList.add('is-resizing');
  };

  const onPointerMove = (event) => {
    const d = drag.current;
    if (!d) return;
    // The panel is on the right: moving the edge to the left makes it wider.
    d.width = clamp(d.startWidth + d.startX - event.clientX, PANEL_MIN_WIDTH, d.max);
    d.panel.style.setProperty('--panel-w', `${d.width}px`);
  };

  const onPointerEnd = () => {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    document.body.classList.remove('is-resizing');
    onResize(d.width);
  };

  const onKeyDown = (event) => {
    const step = { ArrowLeft: KEY_STEP, ArrowRight: -KEY_STEP }[event.key];
    if (!step) return;
    event.preventDefault();
    const current = event.currentTarget.parentElement.offsetWidth;
    onResize(clamp(current + step, PANEL_MIN_WIDTH, getMaxWidth(current)));
  };

  return (
    <div
      className="panel-resizer"
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize panel"
      aria-valuenow={width}
      aria-valuemin={PANEL_MIN_WIDTH}
      aria-valuetext={`${width} pixels wide`}
      tabIndex={0}
      title="Drag to resize · double-click to reset"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerEnd}
      onPointerCancel={onPointerEnd}
      onKeyDown={onKeyDown}
      onDoubleClick={() => onResize(PANEL_DEFAULT_WIDTH)}
    >
      <span className="panel-resizer-grip" aria-hidden="true" />
    </div>
  );
}
