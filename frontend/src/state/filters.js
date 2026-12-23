// The filters of a dashboard without React. Filters = { date, fields }, as the server has them:
//   date    null | { preset } | { last: 4, unit: 'week' } | { start, end }
//   fields  [{ field, values }]
//   slicer  the steps of the date slicer: 'day' | 'month' | 'year', or null; it filters nothing
// The page filters by { filters (of the whole dashboard), cards: { cardId: Filters } } and a click
// on a chart. The server does the filtering; nothing here touches a number.

import { formatDate } from '../components/format';

export const NO_FILTERS = { date: null, fields: [] };

export const PRESETS = [
  { id: 'last_7_days', label: 'Last 7 days' },
  { id: 'last_30_days', label: 'Last 30 days' },
  { id: 'last_90_days', label: 'Last 90 days' },
  { id: 'this_month', label: 'This month' },
  { id: 'last_month', label: 'Last month' },
  { id: 'this_year', label: 'This year' },
  { id: 'all_dates', label: 'All dates' },
];
export const UNITS = ['day', 'week', 'month', 'year'];
export const MAX_LAST = 999;

export const isEmpty = (filters) => !filters?.date && !filters?.fields?.length;

/** Written in one way, so that the same filters compare as equal. */
const plain = ({ date, fields }) => JSON.stringify([
  date?.preset ?? (date ? (date.last ? [date.last, date.unit] : [date.start, date.end]) : null),
  fields.map(({ field, values }) => [field, [...values].sort()]).sort((a, b) => (a[0] < b[0] ? -1 : 1)),
]);
export const sameFilters = (a, b) => plain(a) === plain(b);
const sameSlicer = (a, b) => (a.slicer ?? null) === (b.slicer ?? null);

/** The filters that are saved with a dashboard. */
export const savedFilters = (view) => ({
  filters: view.filters,
  cards: Object.fromEntries(view.cards.filter((card) => !isEmpty(card.filters)).map((card) => [card.id, card.filters])),
});

/** Whether both give the same numbers. */
export function sameNumbers(a, b) {
  const ids = new Set([...Object.keys(a.cards), ...Object.keys(b.cards)]);
  return sameFilters(a.filters, b.filters)
    && [...ids].every((id) => sameFilters(a.cards[id] ?? NO_FILTERS, b.cards[id] ?? NO_FILTERS));
}

/** Whether there is nothing to save: also the steps of the slicer are the same. */
export const sameActive = (a, b) => sameNumbers(a, b) && sameSlicer(a.filters, b.filters);

export const withCard = (active, cardId, filters) => {
  const { [cardId]: _, ...others } = active.cards;
  return { ...active, cards: isEmpty(filters) ? others : { ...others, [cardId]: filters } };
};

/** Without the cards that are not on the dashboard any more. */
export const onlyCards = (active, cards) => ({
  ...active,
  cards: Object.fromEntries(Object.entries(active.cards).filter(([id]) => cards.some((card) => card.id === id))),
});

export const withDate = (filters, date) => ({ ...filters, date });

/** The filters with these values of a field; without values the field is not filtered. */
export const withValues = (filters, field, values) => ({
  ...filters,
  fields: [...filters.fields.filter((f) => f.field !== field), ...(values.length ? [{ field, values }] : [])],
});

export const valuesOf = (filters, field) => filters.fields.find((f) => f.field === field)?.values ?? [];

// -- words -----------------------------------------------------------------------------------------

export function dateText(date) {
  if (date.preset) return PRESETS.find((preset) => preset.id === date.preset)?.label ?? date.preset;
  if (date.last) return date.last === 1 ? `Last ${date.unit}` : `Last ${date.last} ${date.unit}s`;
  return date.start === date.end ? formatDate(date.start) : `${formatDate(date.start)} – ${formatDate(date.end)}`;
}

/** "dine_in" is a code of the data: "dine in" reads better. */
export const valueText = (value) => value.replace(/_/g, ' ');

export function valuesText(values) {
  const names = values.map(valueText);
  return names.length > 3 ? `${names.slice(0, 2).join(', ')} and ${names.length - 2} more` : names.join(', ');
}

/** What is filtered: [{ name: 'date' | field, label, text }], the date first. */
export function filterChips(filters, options) {
  const label = (name) => options?.fields.find((f) => f.name === name)?.label ?? valueText(name);
  return [
    ...(filters.date ? [{ name: 'date', label: 'Date', text: dateText(filters.date) }] : []),
    ...filters.fields.map(({ field, values }) => ({ name: field, label: label(field), text: valuesText(values) })),
  ];
}

export const without = (filters, name) => (name === 'date' ? withDate(filters, null) : withValues(filters, name, []));

/** "Not filtered by channel": the filters that do not fit a card, and why; null when all do. */
export function skippedText(skipped) {
  if (!skipped.length) return null;
  const names = skipped.map((s) => s.label.toLowerCase());
  const list = names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names.at(-1)}` : names[0];
  const reasons = new Set(skipped.map((s) => s.why));
  const why = reasons.size === 1 ? skipped[0].why : skipped.map((s) => `${s.label}: ${s.why}`).join(' ');
  return { text: `Not filtered by ${list}`, why };
}

// -- what can be filtered ----------------------------------------------------------------------------

/**
 * The entries of a filter menu: [{ name, label, field, fits }]. For the whole dashboard (cardId null) with the
 * number of cards each one fits; for a card only those that fit it. A card that is set to stay as it is
 * keeps its period, unless it gets a date of its own.
 */
export function menuEntries(options, cards, cardId = null) {
  if (!options) return [];
  const entries = [
    { name: 'date', label: 'Date', field: null, ids: options.date_cards },
    ...options.fields.map((field) => ({ name: field.name, label: field.label, field, ids: field.cards })),
  ];
  if (cardId) return entries.filter((entry) => entry.ids.includes(cardId)).map(({ ids, ...entry }) => entry);
  const moves = (id) => cards.some((card) => card.id === id && !(card.period.mode === 'fixed' && card.period.can_roll));
  return entries
    .map(({ ids, ...entry }) => ({ ...entry, fits: (entry.name === 'date' ? ids.filter(moves) : ids).length }))
    .filter((entry) => entry.fits > 0);
}

/** "Fits 3 of 4 cards" */
export const fitsText = (fits, total) => (fits === total ? 'Fits every card' : `Fits ${fits} of ${total} cards`);

// -- a click on a chart ------------------------------------------------------------------------------

/** The click on a bar or point; null when it is the one that is on already, or it has no value. */
export function nextClick(click, cardId, value) {
  if (value === null || value === undefined || value === '') return click;
  const text = String(value);
  return click && click.card_id === cardId && click.value === text ? null : { card_id: cardId, value: text };
}

/** "Branch: Khatai" for the filter bar; a point of a chart by month is shown as "2026-11". */
export function clickText(click, options, card) {
  const target = options?.clicks[click.card_id];
  const day = /^\d{4}-\d{2}-\d{2}/.exec(click.value)?.[0];
  const rows = card?.query?.chart_rows?.length ? card.query.chart_rows : card?.query?.sample_rows ?? [];
  const months = day && card?.chart && rows.every((row) => String(row[card.chart.x] ?? '').slice(8, 10) === '01');
  const text = months ? day.slice(0, 7) : day ? formatDate(day) : valueText(click.value);
  return { label: target?.label ?? 'Selected', text };
}

// -- kept while the tab is open -------------------------------------------------------------------------

const key = (id) => `dashboardFilters:${id}`;

export function readKept(id, storage = globalThis.sessionStorage) {
  try {
    const kept = JSON.parse(storage?.getItem(key(id)) ?? 'null');
    return kept?.filters && kept?.cards ? kept : null;
  } catch {
    return null;
  }
}

export function keep(id, active, storage = globalThis.sessionStorage) {
  try {
    if (active) storage?.setItem(key(id), JSON.stringify(active));
    else storage?.removeItem(key(id));
  } catch {
    // no storage: the filters live as long as the page
  }
}
