import { useEffect, useRef, useState } from 'react';

import { dateText, fitsText, MAX_LAST, menuEntries, PRESETS, UNITS, valuesOf, valuesText, valueText, withDate, withValues } from '../state/filters';
import { ChevronIcon } from './icons';

const SEARCH_FROM = 9; // a longer list of values gets a search field

/**
 * The popover behind "Filter": first what to filter by, then its values. A choice acts at once.
 * open: null | 'list' | 'date' | the name of a field. cardId: the menu of one card, else of the dashboard.
 */
export default function FilterMenu({ open, onOpen, options, cards, cardId = null, filters, onChange, children }) {
  const box = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const outside = (event) => {
      if (!box.current?.contains(event.target)) onOpen(null);
    };
    const escape = (event) => {
      if (event.key !== 'Escape') return;
      onOpen(null);
      box.current?.querySelector('[aria-haspopup]')?.focus();
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open, onOpen]);

  const entries = menuEntries(options, cards, cardId);
  const entry = entries.find((e) => e.name === open);
  return (
    <div className="filter-menu" ref={box}>
      {children}
      {open && (
        <div className="filter-panel" role="dialog" aria-label={cardId ? 'Filter this card' : 'Filter the dashboard'}>
          {!entry && (
            <ul>
              {entries.map((e) => {
                const set = e.name === 'date' ? filters.date && dateText(filters.date) : valuesText(valuesOf(filters, e.name));
                return (
                  <li key={e.name}>
                    <button type="button" onClick={() => onOpen(e.name)}>
                      <span>
                        {e.label}
                        <span className="muted small">{set || (cardId ? '' : fitsText(e.fits, cards.length))}</span>
                      </span>
                      <ChevronIcon size={16} className="to-right" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          {entry && (
            <>
              <div className="filter-panel-head">
                <button type="button" className="icon-btn icon-btn-small" aria-label="All filters" title="All filters"
                  onClick={() => onOpen('list')}>
                  <ChevronIcon size={16} className="to-left" />
                </button>
                <b>{entry.label}</b>
                {!cardId && <span className="muted small">{fitsText(entry.fits, cards.length)}</span>}
              </div>
              {entry.name === 'date' ? (
                <DateChoice key="date" date={filters.date} none={cardId ? 'As the dashboard' : 'Each card’s own period'} onChange={(date) => onChange(withDate(filters, date))} />
              ) : (
                <ValueChoice key={entry.name} field={entry.field} values={valuesOf(filters, entry.name)}
                  onChange={(values) => onChange(withValues(filters, entry.name, values))} />
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

function DateChoice({ date, none, onChange }) {
  const [days, setDays] = useState({ start: date?.start ?? '', end: date?.end ?? '' });
  const [way, setWay] = useState(date ? date.preset ?? (date.last ? 'last' : 'custom') : 'none');
  const [last, setLast] = useState({ count: String(date?.last ?? 4), unit: date?.unit ?? 'week' });
  const wrong = days.start && days.end && days.start > days.end;
  const setDay = (name, value) => {
    const next = { ...days, [name]: value };
    setDays(next);
    // A year that is still being typed ("0202-11-01") is not a choice yet.
    if (next.start >= '1900' && next.end >= '1900' && next.start <= next.end) onChange(next);
  };
  const chooseLast = (next) => {
    setLast(next);
    setWay('last');
    const count = Number(next.count);
    if (Number.isInteger(count) && count >= 1 && count <= MAX_LAST) onChange({ last: count, unit: next.unit });
  };
  return (
    <div className="filter-values">
      <label>
        <input type="radio" name="period" checked={way === 'none'} onChange={() => { setWay('none'); onChange(null); }} />
        {none}
      </label>
      <div className="filter-last">
        <label>
          <input type="radio" name="period" checked={way === 'last'} onChange={() => chooseLast(last)} />
          Last
        </label>
        <input type="number" min={1} max={MAX_LAST} step={1} aria-label="How many" value={last.count}
          onChange={(event) => chooseLast({ ...last, count: event.target.value })} />
        <select aria-label="Days, weeks, months or years" value={last.unit}
          onChange={(event) => chooseLast({ ...last, unit: event.target.value })}>
          {UNITS.map((unit) => <option key={unit} value={unit}>{last.count === '1' ? unit : `${unit}s`}</option>)}
        </select>
      </div>
      {PRESETS.map((preset) => (
        <label key={preset.id}>
          <input type="radio" name="period" checked={way === preset.id}
            onChange={() => { setWay(preset.id); onChange({ preset: preset.id }); }} />
          {preset.label}
        </label>
      ))}
      <label>
        <input type="radio" name="period" checked={way === 'custom'} onChange={() => setWay('custom')} />
        Custom dates
      </label>
      {way === 'custom' && (
        <div className="filter-days">
          <label>
            <span className="label">From</span>
            <input type="date" value={days.start} onChange={(event) => setDay('start', event.target.value)} />
          </label>
          <label>
            <span className="label">To</span>
            <input type="date" value={days.end} onChange={(event) => setDay('end', event.target.value)} />
          </label>
        </div>
      )}
      {way === 'custom' && wrong && <p className="error-text small">The first day is after the last one.</p>}
      {way !== 'custom' && <p className="muted small">Counted from the newest day of each data source.</p>}
    </div>
  );
}

function ValueChoice({ field, values, onChange }) {
  const [search, setSearch] = useState('');
  // A chosen value that is not in the list (it was typed by a click, or is gone) can still be taken off.
  const all = [...field.values, ...values.filter((value) => !field.values.includes(value))];
  const found = all.filter((value) => valueText(value).toLowerCase().includes(search.trim().toLowerCase()));
  const toggle = (value) => onChange(values.includes(value) ? values.filter((v) => v !== value) : [...values, value]);
  return (
    <div className="filter-values">
      {all.length >= SEARCH_FROM && (
        <input className="field" type="search" placeholder="Search" aria-label={`Search ${field.label}`} value={search}
          onChange={(event) => setSearch(event.target.value)} />
      )}
      {found.map((value) => (
        <label key={value}>
          <input type="checkbox" checked={values.includes(value)} onChange={() => toggle(value)} />
          {valueText(value)}
        </label>
      ))}
      {found.length === 0 && <p className="muted small">Nothing found.</p>}
      {field.more && <p className="muted small">Only the first {field.values.length} values are listed.</p>}
      {field.sources.length > 1 && <p className="muted small">In {field.sources.join(' and ')}.</p>}
      {values.length > 0 && (
        <button type="button" className="link-btn small" onClick={() => onChange([])}>Clear</button>
      )}
    </div>
  );
}
