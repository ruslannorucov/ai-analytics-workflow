import { useCallback, useState } from 'react';

import { clickText, filterChips, menuEntries, without } from '../state/filters';
import FilterMenu from './FilterMenu';
import { CloseIcon, FilterIcon } from './icons';

/**
 * The filters of the whole dashboard, and the click on a chart that filters the others.
 * They act for the person who looks; "Save for everyone" keeps them (onSave, needs the access code).
 */
export default function FilterBar({ filters: state, view, saving, onSave }) {
  const { options, active, changed, click, busy, error } = state;
  const [open, setOpen] = useState(null);
  const onOpen = useCallback((next) => setOpen(next), []);
  const chips = filterChips(active.filters, options);
  if (!options || (menuEntries(options, view.cards).length === 0 && !changed && chips.length === 0)) return null;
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
          <button type="button" className="link-btn small" disabled={saving} onClick={onSave}
            title="The dashboard opens with these filters for everybody, and its daily insights are about them">
            {saving ? 'Saving…' : 'Save for everyone'}
          </button>
        </span>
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
