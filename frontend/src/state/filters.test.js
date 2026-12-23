import { describe, expect, it } from 'vitest';

import {
  clickText, dateText, filterChips, keep, menuEntries, nextClick, NO_FILTERS, onlyCards, readKept, sameActive, sameFilters,
  sameNumbers,  savedFilters, skippedText, valuesOf, valuesText, withCard, withDate, without, withValues,
} from './filters';

const WEEK = { preset: 'last_7_days' };
const card = (id, more = {}) => ({ id, filters: NO_FILTERS, period: { mode: 'rolling', can_roll: true }, ...more });
const options = {
  date_cards: ['a', 'b', 'c'],
  fields: [
    { name: 'branch', label: 'Branch', values: ['Khatai'], cards: ['a', 'b'] },
    { name: 'channel', label: 'Channel', values: ['dine_in'], cards: ['a'] },
  ],
  clicks: { a: { filter: 'branch', label: 'Branch' }, b: { filter: 'date', label: 'Date' } },
};

describe('a set of filters', () => {
  it('gets, replaces and loses values', () => {
    const branch = withValues(NO_FILTERS, 'branch', ['Khatai']);
    const both = withDate(withValues(branch, 'branch', ['Sabail', 'Khatai']), WEEK);
    expect(valuesOf(both, 'branch')).toEqual(['Sabail', 'Khatai']);
    expect(both.fields).toHaveLength(1);
    expect(without(without(both, 'branch'), 'date')).toEqual(NO_FILTERS);
    expect(valuesOf(NO_FILTERS, 'branch')).toEqual([]);
  });

  it('is the same in any order', () => {
    const a = { date: { preset: 'last_7_days', start: null, end: null }, fields: [{ field: 'x', values: ['1', '2'] }, { field: 'b', values: ['3'] }] };
    const b = { date: WEEK, fields: [{ field: 'b', values: ['3'] }, { field: 'x', values: ['2', '1'] }] };
    expect(sameFilters(a, b)).toBe(true);
    expect(sameFilters(withDate(b, { last: 4, unit: 'week' }), withDate(b, { last: 4, unit: 'month' }))).toBe(false);
    expect(sameFilters(a, withDate(b, { start: '2026-11-01', end: '2026-11-30' }))).toBe(false);
  });

  it('reads as words', () => {
    expect(dateText({ start: '2026-11-01', end: '2026-11-30' })).toBe('1 Nov 2026 – 30 Nov 2026');
    expect([{ last: 4, unit: 'week' }, { last: 1, unit: 'week' }, { preset: 'all_dates' }].map(dateText)).toEqual(['Last 4 weeks', 'Last week', 'All dates']);
    expect(valuesText(['dine_in', 'delivery'])).toBe('dine in, delivery');
    expect(valuesText(['a', 'b', 'c', 'd'])).toBe('a, b and 2 more');
    expect(filterChips({ date: WEEK, fields: [{ field: 'branch', values: ['Khatai'] }] }, options)).toEqual([
      { name: 'date', label: 'Date', text: 'Last 7 days' }, { name: 'branch', label: 'Branch', text: 'Khatai' }]);
  });
});

describe('the filters of the page', () => {
  const view = { filters: withDate(NO_FILTERS, WEEK), cards: [card('a', { filters: withValues(NO_FILTERS, 'branch', ['Khatai']) }), card('b')] };

  it('start with the saved ones', () => {
    const saved = savedFilters(view);
    expect(Object.keys(saved.cards)).toEqual(['a']);
    expect(sameActive(saved, { ...saved, cards: { ...saved.cards, b: NO_FILTERS } })).toBe(true);
    expect(sameActive(saved, withCard(saved, 'a', NO_FILTERS))).toBe(false);
    expect(onlyCards(saved, [card('b')]).cards).toEqual({});
    const byYear = { ...saved, filters: { ...saved.filters, slicer: 'year' } }; // to be saved, but nothing to calculate
    expect([sameActive(saved, byYear), sameNumbers(saved, byYear)]).toEqual([false, true]);
  });

  it('are kept while the tab is open, also without storage', () => {
    const items = {};
    const storage = { getItem: (k) => items[k] ?? null, setItem: (k, v) => { items[k] = v; }, removeItem: (k) => { delete items[k]; } };
    keep('1', savedFilters(view), storage);
    expect(readKept('1', storage)).toEqual(savedFilters(view));
    keep('1', null, storage);
    expect(readKept('1', storage)).toBeNull();
    expect(readKept('1', { getItem: () => '{broken' })).toBeNull();
    expect(readKept('1', undefined)).toBeNull();
  });
});

describe('a filter menu', () => {
  it('says how many cards a filter fits; a card that stays as it is keeps its period', () => {
    const cards = [card('a'), card('b', { period: { mode: 'fixed', can_roll: true } }), card('c', { period: { mode: 'fixed', can_roll: false } })];
    expect(menuEntries(options, cards).map((e) => [e.name, e.fits])).toEqual([['date', 2], ['branch', 2], ['channel', 1]]);
    expect(menuEntries(null, cards)).toEqual([]);
  });

  it('of a card lists only what fits it', () => {
    expect(menuEntries(options, [], 'b').map((e) => e.name)).toEqual(['date', 'branch']);
  });
});

it('says which filters do not fit a card', () => {
  const none = { label: 'Channel', why: 'Its data does not have this field.' };
  expect(skippedText([])).toBeNull();
  expect(skippedText([none])).toEqual({ text: 'Not filtered by channel', why: none.why });
  expect(skippedText([{ label: 'Date', why: 'It compares periods.' }, none])).toEqual({
    text: 'Not filtered by date or channel', why: 'Date: It compares periods. Channel: Its data does not have this field.' });
});

describe('a click on a chart', () => {
  it('selects, moves and clears with the second click', () => {
    const first = nextClick(null, 'a', 'Khatai');
    expect(first).toEqual({ card_id: 'a', value: 'Khatai' });
    expect(nextClick(first, 'a', 'Sabail').value).toBe('Sabail');
    expect(nextClick(first, 'a', 'Khatai')).toBeNull();
    expect(nextClick(first, 'a', null)).toBe(first); // a bar without a name filters nothing
  });

  it('reads as words', () => {
    const chart = (...days) => ({ chart: { x: 'day' }, query: { sample_rows: days.map((day) => ({ day })) } });
    expect(clickText({ card_id: 'a', value: 'dine_in' }, options, chart())).toEqual({ label: 'Branch', text: 'dine in' });
    expect(clickText({ card_id: 'b', value: '2026-11-01' }, options, chart('2026-10-01', '2026-11-01')).text).toBe('2026-11');
    expect(clickText({ card_id: 'b', value: '2026-11-01' }, options, chart('2026-11-01', '2026-11-02')).text).toBe('1 Nov 2026');
  });
});
