import { describe, expect, it } from 'vitest';

import {
  addDays, amount, bars, changeText, changeTone, headline, longDay, neighbours, scopeItems, scopeNumbers, shortDay, suggestions,
} from './dashboard';

const scope = (name, value, usual, change_pct, more = {}) => ({
  name, label: name ?? 'All branches', has_data: true, kpis: [{ label: 'Net sales', value, usual, change_pct }], ...more,
});
const numbers = {
  day: '2026-12-21', weekday: 'Monday',
  scopes: [scope(null, 510, 500, 2), scope('Khatai', 330, 300, 10), scope('Yasamal', 180, 240, -25)],
};
const [all, khatai, yasamal] = numbers.scopes;

describe('dashboard', () => {
  it('shows the chosen branch, or all when it is not there', () => {
    expect(scopeNumbers(numbers, 'Yasamal')).toBe(yasamal);
    expect(scopeNumbers(numbers, null)).toBe(all);
    expect(scopeNumbers(numbers, 'Closed branch')).toBe(all);
  });

  it('writes days without shifting them to another time zone', () => {
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01');
    expect(shortDay('2026-12-21')).toBe('21 Dec');
    expect(longDay('2026-12-21')).toBe('Mon, 21 Dec 2026');
  });

  it('offers only days that have data', () => {
    const view = (day) => ({ first_day: '2026-12-20', latest_day: '2026-12-22', numbers: { day } });
    expect(neighbours(view('2026-12-21'))).toEqual({ previous: '2026-12-20', next: '2026-12-22' });
    expect(neighbours(view('2026-12-20')).previous).toBeNull();
    expect(neighbours(view('2026-12-22')).next).toBeNull();
  });

  it('writes a change with its sign and marks only notable ones', () => {
    expect([10, -8.7, 0, null].map(changeText)).toEqual(['+10.0%', '−8.7%', '0.0%', '']);
    expect([5, -5, 4.9, 0, null].map(changeTone)).toEqual(['up', 'down', 'flat', 'flat', 'flat']);
    expect([amount(8703.53), amount(45.5, 2), amount(null)]).toEqual(['8,704', '45.50', '–']);
  });

  it('says how the day went in one sentence', () => {
    expect(headline(numbers, all)).toBe('Net sales 2.0% above a usual Monday');
    expect(headline(numbers, yasamal)).toBe('Yasamal: net sales 25.0% below a usual Monday');
    expect(headline(numbers, scope(null, 5, null, null))).toBe('Net sales cannot be compared yet: too few earlier Mondays.');
    expect(headline(numbers, scope('Khatai', null, 300, null, { has_data: false }))).toBe('No sales were recorded on this Monday.');
  });

  it('compares the branches on one scale, with a mark for the usual day', () => {
    expect(bars(scopeItems(numbers)).map((b) => [b.item, Math.round(b.width), Math.round(b.mark)])).toEqual([
      ['Khatai', 100, 91], ['Yasamal', 55, 73],
    ]);
    expect(bars([{ item: 'Closed', value: null, usual: null }])[0]).toMatchObject({ width: 0, mark: null });
  });

  it('suggests a question about the branch that changed most', () => {
    expect(suggestions(numbers).at(-1)).toBe('Why were Yasamal sales below usual?');
    expect(suggestions({ ...numbers, scopes: [all, { ...khatai, kpis: [{ value: 1, usual: null, change_pct: null }] }] })).toHaveLength(2);
  });
});
