import { useEffect, useRef, useState } from 'react';

import { dateText } from '../state/filters';
import { cellCount, cellText, dateOf, daysOf, edgesOf, marksOf, moved, SLICERS, usualSlicer } from '../state/slicer';
import { formatDate } from './format';
import { CloseIcon } from './icons';

const WAIT_MS = 200; // while a handle moves, only the slicer follows; the charts when it rests
const MARK_PX = 25; // room for "May"

/**
 * The period of the whole dashboard as a line with two handles, in steps of days, months or years.
 * first, last: the days of the data. date: the filter, null for each card's own period.
 * onMenu opens the menu with "Last 4 weeks" and exact days.
 */
export default function DateSlicer({ first, last, date, unit: chosen, onChange, onUnit, onMenu }) {
  const unit = chosen ?? usualSlicer(first, last);
  const n = cellCount(unit, first, last);
  const [draft, setDraft] = useState(null); // the edges while they move
  const edges = draft ?? edgesOf(date, unit, first, last);
  const shown = draft ? dateOf(draft, unit, first, last) : date;

  const send = useRef(null);
  send.current = () => {
    onChange(dateOf(draft, unit, first, last));
    setDraft(null);
  };
  useEffect(() => {
    if (!draft) return undefined;
    const timer = setTimeout(() => send.current(), WAIT_MS);
    return () => clearTimeout(timer);
  }, [draft]);

  const line = useRef(null);
  const [room, setRoom] = useState(12);
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setRoom(Math.floor(entry.contentRect.width / MARK_PX)));
    observer.observe(line.current);
    return () => observer.disconnect();
  }, []);

  const [start, end] = shown ? daysOf(shown, first, last) : [];
  const days = shown && `${formatDate(start < first ? first : start)} – ${formatDate(end > last ? last : end)}`;
  const name = shown && !shown.start ? dateText(shown) : null;
  const at = (edge) => `${(edge / n) * 100}%`;
  const handle = (which, edge) => (
    <input type="range" min={0} max={n} step={1} value={edge} aria-label={which === 'from' ? 'From' : 'To'}
      aria-valuetext={cellText(which === 'from' ? edge : edge - 1, unit, first)}
      // At the right end the left handle has to be on top, or neither could be moved.
      style={which === 'from' && edge > n / 2 ? { zIndex: 2 } : undefined}
      onChange={(event) => setDraft(moved(edges, which, Number(event.target.value)))} />
  );
  return (
    <div className={`slicer ${shown ? '' : 'is-off'}`} role="group" aria-label="Date slicer">
      <div className="slicer-head">
        <button type="button" className="slicer-date" title="Last days, weeks or months, and exact dates" onClick={onMenu}>
          <span className="muted">Date:</span> <b>{name ?? days ?? 'Each card’s own period'}</b>
          {name && ' '}
          {name && <span className="muted small">{days}</span>}
        </button>
        {shown && (
          <button type="button" className="icon-btn icon-btn-small" aria-label="Remove the filter Date" title="Each card’s own period"
            onClick={() => { setDraft(null); onChange(null); }}>
            <CloseIcon size={14} />
          </button>
        )}
        <div className="seg-group" role="group" aria-label="Steps of the slicer">
          {SLICERS.map((s) => (
            <button key={s.id} type="button" className={`seg ${s.id === unit ? 'is-on' : ''}`} aria-pressed={s.id === unit}
              onClick={() => onUnit(s.id)}>{s.label}</button>
          ))}
        </div>
      </div>
      <div className="slicer-line">
        <span className="slicer-rail" />
        <span className="slicer-range" style={{ '--from-n': edges[0] / n, '--to-n': edges[1] / n }} />
        {handle('from', edges[0])}
        {handle('to', edges[1])}
      </div>
      <div className="slicer-marks" ref={line}>
        {marksOf(unit, first, last, room).map((mark) => {
          const text = [...new Set([mark.from, mark.to - 1])].map((cell) => cellText(cell, unit, first)).join(' to ');
          return (
            <button key={mark.from} type="button" title={text} aria-label={`Only ${text}`}
              style={{ left: at(mark.from), width: at(mark.to - mark.from) }}
              onClick={() => { setDraft(null); onChange(dateOf([mark.from, mark.to], unit, first, last)); }}>
              {mark.text}{mark.year && <span className="muted">{mark.year}</span>}
            </button>
          );
        })}
      </div>
    </div>
  );
}
