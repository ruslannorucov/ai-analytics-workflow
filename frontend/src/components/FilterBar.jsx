import { useCallback, useState } from 'react';

import { clickText, filterChips, menuEntries, withDate, without } from '../state/filters';
import DateSlicer from './DateSlicer';
import FilterMenu from './FilterMenu';
import { CloseIcon, FilterIcon } from './icons';

/**
 * The filters of the whole dashboard, with the slicer for its period, and the click on a chart that filters the others.
 * They act for the person who looks; "Save for everyone" keeps them (onSave; null for a viewer).
 */
export default function FilterBar({ filters: state, view, saving, onSave }) {
  const { options, active, changed, click, busy, error } = state;
  const [open, setOpen] = useState(null);
  const onOpen = useCallback((next) => setOpen(next), []);
  const entries = menuEntries(options, view.cards);
  const sliced = Boolean(options?.first_day) && entries.some((entry) => entry.name === 'date');
  const all = filterChips(active.filters, options);
  if (!options || (entries.length === 0 && !changed && all.length === 0)) return null;
  const chips = sliced ? all.filter((chip) => chip.name !== 'date') : all; // the slicer shows the date itself
  const change = (filters) => state.change({ ...active, filters });
  const source = click && view.cards.find((card) => card.id === click.card_id);
  const clicked = click && clickText(click, options, source);
  return (
    <div className="filter-bar" role="group" aria-label="Filters">
      <FilterMenu open={open} onOpen={onOpen} options={options} cards={view.cards} filters={active.filters} onChange={change}>
        <button type="button" className="btn btn-small" aria-haspopup="dialog" aria-expanded={Boolean(open)}
          onClick={() => setOpen(open ? null : 'list')}>
          <FilterIcon size={15} /> Filter
        </button>
      </FilterMenu>
      {chips.map((chip) => (
        <Chip key={chip.name} label={chip.label} text={chip.text} onOpen={() => setOpen(chip.name)}
          onRemove={() => change(without(active.filters, chip.name))} />
      ))}
      {clicked && (
        <Chip label={clicked.label} text={clicked.text} from={source.chart.title} onRemove={() => state.setClick(null)} />
      )}
      <span className="muted small" role="status">{busy ? 'Filtering…' : ''}</span>
      {changed && (
        <span className="filter-save">
          <button type="button" className="link-btn small" onClick={state.reset}>Reset</button>
          {onSave && (
            <button type="button" className="link-btn small" disabled={saving} onClick={onSave}
              title="The dashboard opens with these filters for everybody, and its daily insights are about them">
              {saving ? 'Saving…' : 'Save for everyone'}
            </button>
          )}
        </span>
      )}
      {sliced && (
        <DateSlicer first={options.first_day} last={options.last_day} date={active.filters.date} unit={active.filters.slicer}
          onChange={(date) => change(withDate(active.filters, date))}
          onUnit={(slicer) => change({ ...active.filters, slicer })}
          onMenu={() => setOpen('date')} />
      )}
      {error && (
        <p className="error-text small" role="alert">
          The filters did not work: {error}{' '}
          <button type="button" className="link-btn small" onClick={state.retry}>Try again</button>
        </p>
      )}
    </div>
  );
}

function Chip({ label, text, from, onOpen, onRemove }) {
  const words = <><span className="muted">{label}:</span> {text}</>;
  return (
    <span className={`filter-chip ${onOpen ? '' : 'is-click'}`} title={from ? `Selected in “${from}”` : undefined}>
      {onOpen ? <button type="button" className="filter-chip-text" onClick={onOpen}>{words}</button>
        : <span className="filter-chip-text">{words}</span>}
      <button type="button" className="filter-chip-remove" aria-label={`Remove the filter ${label}`} onClick={onRemove}>
        <CloseIcon size={14} />
      </button>
    </span>
  );
}
