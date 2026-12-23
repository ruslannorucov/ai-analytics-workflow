import { describe, expect, it } from 'vitest';

import {
  BAR_ROWS, axisLabels, chartQuery, chartSeries, isEdited, leftOutNote, move, newChart, numberColumns, shortNumber, sourceLine,
  splitColumns,
} from './charts';

const MONTHLY = {
  purpose: 'Monthly sales',
  columns: ['month', 'orders', 'note'],
  row_count: 3,
  sample_rows: [
    { month: '2018-01-01', orders: 10, note: 'a' },
    { month: '2018-02-01', orders: null, note: 'b' },
    { month: '2018-03-01', orders: 12.5, note: 'c' },
  ],
};
const STATES = {
  purpose: 'By state',
  columns: ['state', 'revenue'],
  row_count: 27,
  sample_rows: [{ state: 'SP', revenue: 1 }],
  chart_rows: Array.from({ length: 27 }, (_, i) => ({ state: `S${i}`, revenue: 100 - i })),
};

describe('charts', () => {
  it('finds the query and its number columns', () => {
    expect(chartQuery({ query: ' monthly SALES ' }, { queries: [MONTHLY] })).toBe(MONTHLY);
    expect(chartQuery({ query: 'other' }, { queries: [MONTHLY] })).toBeNull();
    expect(numberColumns(MONTHLY)).toEqual(['orders']);
  });

  it('shortens dates and numbers like the PDF', () => {
    expect(axisLabels(['2018-01-01', '2018-02-01'])).toEqual(['2018-01', '2018-02']);
    expect(axisLabels(['2018-01-05T00:00:00', '2018-01-06'])).toEqual(['2018-01-05', '2018-01-06']);
    expect(axisLabels(['SP', 'RJ'])).toEqual(['SP', 'RJ']);
    expect([shortNumber(1250), shortNumber(2_500_000), shortNumber(12.345)]).toEqual(['1.3K', '2.5M', '12.35']);
  });

  it('draws from the chart rows and cuts bars at BAR_ROWS', () => {
    const line = chartSeries({ type: 'line', x: 'month', y: ['orders'] }, MONTHLY);
    expect(line.labels).toEqual(['2018-01', '2018-02', '2018-03']);
    expect(line.series[0].values).toEqual([10, null, 12.5]);
    const bars = chartSeries({ type: 'hbar', x: 'state', y: ['revenue'] }, STATES);
    expect([bars.shown, bars.total]).toEqual([BAR_ROWS, 27]);
    expect(sourceLine({ type: 'hbar', x: 'state', y: ['revenue'] }, STATES)).toBe(
      'Source: By state (first 15 of 27 rows). Values: Revenue.',
    );
  });

  // The same cases as in backend/tests/test_charts.py: page and exports draw the same lines.
  describe('a line per category', () => {
    const result = (rows) => ({ purpose: 'By branch', columns: Object.keys(rows[0]), row_count: rows.length, sample_rows: rows });
    const line = (rest = {}) => ({ type: 'line', x: 'month', y: ['sales'], ...rest });
    const BRANCHES = result([
      { month: '2026-10-01', branch: 'Nizami', sales: 5, last_year: 4 },
      { month: '2026-10-01', branch: 'Khatai', sales: 3, last_year: 2 },
      { month: '2026-09-01', branch: 'Nizami', sales: 6, last_year: null },
    ]);

    it('has a line per branch, in order of the months, with gaps', () => {
      const { labels, periods, series } = chartSeries(line(), BRANCHES);
      expect(labels).toEqual(['2026-09', '2026-10']);
      expect(periods).toEqual(['2026-09-01', '2026-10-01']);
      expect(series).toEqual([
        { name: 'Khatai', values: [null, 3], color: 0, dashed: false },
        { name: 'Nizami', values: [6, 5], color: 1, dashed: false },
      ]);
      expect(sourceLine(line(), BRANCHES)).toBe('Source: By branch (3 rows). Values: Sales, one line per branch.');
    });

    it('draws a benchmark dashed in the colour of its branch, and no third value', () => {
      const chart = line({ y: ['sales', 'last_year'], benchmark: 'last_year' });
      expect(chartSeries(chart, BRANCHES).series.map((s) => [s.name, s.color, s.dashed])).toEqual([
        ['Khatai', 0, false], ['Khatai, last year', 0, true], ['Nizami', 1, false], ['Nizami, last year', 1, true],
      ]);
      expect(sourceLine(chart, BRANCHES)).toContain('one line per branch. Dashed: Last year.');
      expect(sourceLine(line({ y: ['sales', 'last_year'] }), BRANCHES)).toContain('Not drawn: Last year.');
    });

    it('keeps the largest when there are many', () => {
      const many = result(['a', 'b', 'c', 'd', 'e', 'f', 'g'].flatMap((branch, i) => [
        { month: '2026-09-01', branch, sales: i }, { month: '2026-10-01', branch, sales: i }]));
      expect(chartSeries(line(), many).series.map((s) => s.name)).toEqual(['c', 'd', 'e', 'f', 'g']);
      expect(sourceLine(line(), many)).toContain('one line per branch, the 5 largest of 7.');
      expect(leftOutNote(line(), many)).toBe('Lines: the 5 largest of 7.');
      expect(leftOutNote(line(), BRANCHES)).toBeNull();
    });

    it('joins two categories when one does not explain the repeats', () => {
      const two = result(['A', 'B'].flatMap((branch) => ['in', null].map((channel) => ({ month: '2026-09-01', branch, channel, sales: 1 }))));
      expect(splitColumns(line(), two)).toEqual(['branch', 'channel']);
      expect(chartSeries(line(), two).series.map((s) => s.name)).toEqual(['A, (empty)', 'A, in', 'B, (empty)', 'B, in']);
    });

    it('leaves every other chart as it is', () => {
      expect(splitColumns(line({ type: 'bar' }), BRANCHES)).toEqual([]);
      expect(splitColumns(line({ y: ['orders'] }), MONTHLY)).toEqual([]);
      const unexplained = result([{ month: '2026-09-01', sales: 1 }, { month: '2026-09-01', sales: 2 }]);
      expect(splitColumns(line(), unexplained)).toEqual([]);
      expect(chartSeries(line(), unexplained).series[0].values).toEqual([1, 2]);
    });
  });

  it('suggests a first chart for a query', () => {
    expect(newChart(MONTHLY)).toMatchObject({ type: 'line', x: 'month', y: ['orders'], title: 'Orders by Month' });
    expect(newChart(STATES)).toMatchObject({ type: 'hbar', x: 'state', y: ['revenue'] });
    expect(newChart({ purpose: 'x', columns: ['a'], sample_rows: [{ a: 'b' }] })).toBeNull();
  });

  it('marks edited charts and moves them', () => {
    const chart = { query: 'q', type: 'bar', x: 'a', y: ['b'], title: 't', caption: '' };
    expect(isEdited(chart, [chart])).toBe(false);
    expect(isEdited({ ...chart, title: 'new' }, [chart])).toBe(true);
    expect(isEdited({ ...chart, benchmark: 'orders' }, [chart])).toBe(true);
    expect(move([1, 2, 3], 0, 1)).toEqual([2, 1, 3]);
    expect(move([1, 2, 3], 0, -1)).toEqual([1, 2, 3]);
  });
});
