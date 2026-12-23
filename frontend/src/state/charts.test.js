import { describe, expect, it } from 'vitest';

import {
  BAR_ROWS, axisLabels, chartQuery, chartSeries, isEdited, move, newChart, numberColumns, shortNumber, sourceLine,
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
