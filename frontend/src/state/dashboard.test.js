import { describe, expect, it } from 'vitest';

import { cardGroups, chartCard, numberCard, shortList, summary } from './dashboard';

const card = (id, size, dataset = 'restaurant') => ({ id, size, dataset });

describe('dashboard', () => {
  it('names a result by its run, and never sends its numbers', () => {
    const chart = { query: 'Sales by month', type: 'line', x: 'month', y: ['sales'], title: 'Sales' };
    expect(chartCard('r1', chart)).toEqual({ run_id: 'r1', chart });
    expect(numberCard('r1', { name: 'q1_total', value: 842300, unit: 'AZN' })).toEqual({ run_id: 'r1', metric: 'q1_total' });
  });

  it('keeps the page order of the server within tiles and charts', () => {
    const { numbers, charts } = cardGroups([card(1, 'number'), card(2, 'number'), card(3, 'wide'), card(4, 'half')]);
    expect([numbers.map((c) => c.id), charts.map((c) => c.id)]).toEqual([[1, 2], [3, 4]]);
  });

  it('says what is on the page and from how many sources', () => {
    expect(summary([])).toBe('');
    expect(summary([card(1, 'wide')])).toBe('1 chart from 1 data source');
    expect(summary([card(1, 'number'), card(2, 'half', 'file_1'), card(3, 'half')])).toBe('2 charts and 1 number from 2 data sources');
  });

  it('shortens a long list but keeps the open item in it', () => {
    const items = Array.from({ length: 10 }, (_, i) => ({ id: i }));
    const ids = (...args) => shortList(items, ...args).map((i) => i.id);
    expect(ids(3, null)).toEqual([0, 1, 2]);
    expect(ids(3, 7)).toEqual([0, 1, 2, 7]);
    expect(ids(3, null, true)).toHaveLength(10);
    expect(ids(9, null)).toHaveLength(10); // "Show all" for a single item would save nothing
  });
});
