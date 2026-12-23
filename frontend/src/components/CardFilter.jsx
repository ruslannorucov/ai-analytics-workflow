import { useCallback, useState } from 'react';

import { filterChips, isEmpty, menuEntries, NO_FILTERS, skippedText, withCard } from '../state/filters';
import FilterMenu from './FilterMenu';
import { FilterIcon } from './icons';

/** The filter button of one card: what is set here counts on this card only, and wins over the dashboard. */
export function CardFilterButton({ card, name, filters: state }) {
  const [open, setOpen] = useState(null);
  const onOpen = useCallback((next) => setOpen(next), []);
  const own = state.active.cards[card.id] ?? NO_FILTERS;
  if (menuEntries(state.options, [], card.id).length === 0) return null;
  return (
    <FilterMenu open={open} onOpen={onOpen} options={state.options} cards={[]} cardId={card.id} filters={own}
      onChange={(next) => state.change(withCard(state.active, card.id, next))}>
      <button type="button" className="icon-btn icon-btn-small" aria-haspopup="dialog" aria-expanded={Boolean(open)}
        aria-pressed={!isEmpty(own)} title="Filter this card" aria-label={`Filter "${name}"`}
        onClick={() => setOpen(open ? null : 'list')}>
        <FilterIcon size={16} />
      </button>
    </FilterMenu>
  );
}

/** Under the title of a card: its own filters, and those of the dashboard that do not fit it. */
export function CardFilterNote({ card, options }) {
  const [why, setWhy] = useState(false);
  const own = filterChips(card.filters, options);
  const skipped = skippedText(card.filtered.skipped);
  if (!own.length && !skipped) return null;
  return (
    <div className="card-filters small">
      {own.length > 0 && (
        <span className="card-own"><FilterIcon size={13} /> {own.map((chip) => `${chip.label}: ${chip.text}`).join(' · ')}</span>
      )}
      {skipped && (
        <button type="button" className="card-skipped" title={skipped.why} aria-expanded={why} onClick={() => setWhy(!why)}>
          {skipped.text}{why && `. ${skipped.why}`}
        </button>
      )}
    </div>
  );
}
