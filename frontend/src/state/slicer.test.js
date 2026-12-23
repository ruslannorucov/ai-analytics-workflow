import { describe, expect, it } from 'vitest';

import { cellCount, cellText, dateOf, daysOf, edgesOf, marksOf, moved, usualSlicer } from './slicer';

const FIRST = '2025-12-05';
const LAST = '2026-11-28';
const SEPTEMBER = { start: '2026-09-01', end: '2026-09-30' };

describe('the line of the slicer', () => {
  it('has a cell for every day, month or year of the data', () => {
    expect(['day', 'month', 'year'].map((unit) => cellCount(unit, FIRST, LAST))).toEqual([359, 12, 2]);
    expect([usualSlicer('2026-10-01', LAST), usualSlicer(FIRST, LAST), usualSlicer('2016-01-01', LAST)]).toEqual(['day', 'month', 'year']);
    expect([cellText(9, 'month', FIRST), cellText(1, 'year', FIRST), cellText(1, 'day', FIRST)]).toEqual(['Sep 2026', '2026', '6 Dec 2025']);
  });

  it('turns the handles into whole days, months or years', () => {
    expect(dateOf([9, 10], 'month', FIRST, LAST)).toEqual(SEPTEMBER);
    expect(dateOf([8, 12], 'month', FIRST, LAST)).toEqual({ start: '2026-08-01', end: '2026-11-30' });
    expect(dateOf([1, 2], 'year', FIRST, LAST)).toEqual({ start: '2026-01-01', end: '2026-12-31' });
    expect(dateOf([0, 1], 'day', FIRST, LAST)).toEqual({ start: FIRST, end: FIRST });
    expect(dateOf([0, 12], 'month', FIRST, LAST)).toEqual({ preset: 'all_dates' }); // right tomorrow too
  });

  it('shows a filter where it is, also one from the menu', () => {
    expect(edgesOf(SEPTEMBER, 'month', FIRST, LAST)).toEqual([9, 10]);
    expect(edgesOf(SEPTEMBER, 'year', FIRST, LAST)).toEqual([1, 2]);
    expect(edgesOf({ last: 1, unit: 'week' }, 'day', FIRST, LAST)).toEqual([352, 359]);
    expect(edgesOf(null, 'month', FIRST, LAST)).toEqual([0, 12]);
    expect(edgesOf({ start: '2020-01-01', end: '2020-02-01' }, 'month', FIRST, LAST)).toEqual([0, 1]); // before the data
  });

  it('never lets one handle pass the other', () => {
    expect(moved([3, 6], 'from', 9)).toEqual([5, 6]);
    expect(moved([3, 6], 'to', 0)).toEqual([3, 4]);
    expect(moved([3, 6], 'to', 12)).toEqual([3, 12]);
  });

  it('names what there is room for', () => {
    const marks = marksOf('month', FIRST, LAST, 20);
    expect(marks.map((mark) => mark.text + mark.year).slice(0, 3)).toEqual(['Dec2025', 'Jan2026', 'Feb']);
    expect(marksOf('month', FIRST, LAST, 12).slice(0, 2).map((mark) => mark.year)).toEqual(['', '2026']);
    expect(marksOf('month', FIRST, LAST, 5).map((mark) => [mark.from, mark.to])).toEqual([[0, 3], [3, 6], [6, 9], [9, 12]]);
    const days = marksOf('day', FIRST, LAST, 20);
    expect([days[0], days[1], days.at(-1)].map(({ from, to }) => [from, to])).toEqual([[0, 27], [27, 58], [331, 359]]);
  });
});

// The same cases as test_relative_periods_count_from_the_newest_day_of_the_data in the backend.
describe('a relative period', () => {
  it.each([
    [{ preset: 'last_7_days' }, '2026-03-04', '2026-03-10'],
    [{ preset: 'last_30_days' }, '2026-02-09', '2026-03-10'],
    [{ preset: 'last_90_days' }, '2025-12-11', '2026-03-10'],
    [{ preset: 'this_month' }, '2026-03-01', '2026-03-10'],
    [{ preset: 'last_month' }, '2026-02-01', '2026-02-28'],
    [{ preset: 'this_year' }, '2026-01-01', '2026-03-10'],
    [{ last: 4, unit: 'day' }, '2026-03-07', '2026-03-10'],
    [{ last: 1, unit: 'week' }, '2026-03-04', '2026-03-10'],
    [{ last: 4, unit: 'month' }, '2025-11-11', '2026-03-10'],
    [{ last: 1, unit: 'year' }, '2025-03-11', '2026-03-10'],
  ])('%o', (date, start, end) => {
    expect(daysOf(date, '2020-01-01', '2026-03-10')).toEqual([start, end]);
  });

  it('is whole months when the data ends with one', () => {
    expect(daysOf({ last: 3, unit: 'month' }, FIRST, '2026-11-30')).toEqual(['2026-09-01', '2026-11-30']);
    expect(daysOf({ last: 1, unit: 'month' }, FIRST, '2026-03-30')).toEqual(['2026-02-28', '2026-03-30']);
  });
});
