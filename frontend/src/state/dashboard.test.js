import { describe, expect, it } from 'vitest';

import {
  cardGroups, changeCard, chartCard, draftCard, draftChanges, draftProblem, findResults, newDraft, numberCard, periodHints,
  periodText, shortList, summary, usedOn,
} from './dashboard';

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

describe('the period of a card', () => {
  it('names the days it covers', () => {
    expect(periodText({ start: '2026-08-01', end: '2026-11-30' })).toBe('1 Aug – 30 Nov 2026');
    expect(periodText({ start: '2025-12-01', end: '2026-11-30' })).toBe('1 Dec 2025 – 30 Nov 2026');
    expect(periodText({ start: '2026-11-30', end: '2026-11-30' })).toBe('30 Nov 2026');
    expect(periodText({ start: null, end: '2026-11-30' })).toBe('up to 30 Nov 2026');
    expect(periodText({ start: null, end: null })).toBe('');
  });

  it('shows what each choice means with real dates', () => {
    const next = { data_end: '2026-12-31', start: '2026-10-01', end: '2026-12-31' };
    const hints = periodHints({ start: '2026-08-01', end: '2026-11-30', next });
    expect(hints.rolling).toBe('Refreshed every day. Once the data reaches 31 Dec 2026: 1 Oct – 31 Dec 2026.');
    expect(hints.fixed).toBe('Stays 1 Aug – 30 Nov 2026.');
    expect(periodHints({ start: null, end: null, next: null }).rolling).toBe('Refreshed every day.');
  });
});

describe('the Edit mode', () => {
  const chart = { query: 'Sales', type: 'line', x: 'month', y: ['sales'], title: 'Sales', caption: '', colors: null };
  const view = {
    title: 'Branches',
    cards: [
      { id: 'n', size: 'number', chart: null, metric: { name: 'q1_total', value: 5, description: null }, brief: '', period: { mode: 'fixed' } },
      { id: 'c', size: 'wide', chart, metric: null, brief: '', period: { mode: 'rolling' } },
    ],
  };

  it('sends nothing when nothing is different', () => {
    const draft = newDraft(view);
    expect(draftChanges(view, draft)).toBeNull();
    const there = changeCard(draft, 'c', { chart: { ...chart, type: 'bar' } });
    expect(draftChanges(view, changeCard(there, 'c', { chart: { ...chart } }))).toBeNull(); // changed and changed back
  });

  it('sends another choice for the period, and nothing when it is the same', () => {
    const draft = changeCard(newDraft(view), 'c', { period: 'fixed' });
    expect(draftCard(view.cards[1], draft).period.mode).toBe('fixed');
    expect(draftChanges(view, draft)).toEqual({ cards: [{ id: 'c', period: 'fixed' }] });
    expect(draftChanges(view, changeCard(draft, 'c', { period: 'rolling' }))).toBeNull();
  });

  it('shows a change at once and sends only that', () => {
    let draft = changeCard(newDraft(view), 'c', { chart: { ...chart, type: 'bar' } });
    draft = changeCard(draft, 'c', { brief: 'Weekends' });
    draft = changeCard(draft, 'n', { title: 'All sales' });
    const [number, sales] = view.cards.map((card) => draftCard(card, draft));
    expect([number.metric.description, number.metric.value]).toEqual(['All sales', 5]);
    expect([sales.chart.type, sales.brief]).toEqual(['bar', 'Weekends']);
    expect(draftChanges(view, { ...draft, title: ' Shops ' })).toEqual({
      title: 'Shops',
      cards: [{ id: 'n', title: 'All sales' }, { id: 'c', chart: { ...chart, type: 'bar' }, brief: 'Weekends' }],
    });
  });

  it('sends a removed card without its other changes', () => {
    const draft = { ...changeCard(newDraft(view), 'c', { brief: 'x' }), removed: ['c'] };
    expect(draftChanges(view, draft)).toEqual({ remove: ['c'] });
  });

  it('asks for the titles that are missing, but not of a removed card', () => {
    const draft = changeCard(newDraft(view), 'c', { chart: { ...chart, title: ' ' } });
    expect(draftProblem(view, newDraft(view))).toBeNull();
    expect(draftProblem(view, draft)).toMatch(/title/);
    expect(draftProblem(view, { ...draft, removed: ['c'] })).toBeNull();
    expect(draftProblem(view, { ...newDraft(view), title: '' })).toMatch(/name/);
  });
});

describe('"Add chart"', () => {
  const run = (id, title, dataset, charts, numbers = []) => ({
    run_id: id, analysis_title: title, question: null, dataset_name: dataset,
    charts: charts.map((name) => ({ chart: { title: name, caption: '' }, added: false })),
    numbers: numbers.map((name) => ({ metric: { name, description: null }, added: true })),
  });
  const runs = [
    run('r1', 'Filialların satışı', 'Restaurant demo', ['Sabail sells the most', 'Sales by day'], ['q1_net_sales_total']),
    run('r2', 'Delivery delays', 'Olist e-commerce', ['Late deliveries by month']),
  ];
  const titles = (search) => findResults(runs, search).map(({ run: r, items }) => [r.run_id, items.map((i) => i.title)]);

  it('lists the charts, then the numbers, of every analysis', () => {
    expect(titles('')).toEqual([
      ['r1', ['Sabail sells the most', 'Sales by day', 'Net sales total']], ['r2', ['Late deliveries by month']],
    ]);
    expect(findResults(runs, '')[0].items[2]).toMatchObject({ card: { run_id: 'r1', metric: 'q1_net_sales_total' }, added: true });
  });

  it('finds every word in the result, its analysis or its data source, with or without accents', () => {
    expect(titles('SABAIL')).toEqual([['r1', ['Sabail sells the most']]]);
    expect(titles('olist late')).toEqual([['r2', ['Late deliveries by month']]]);
    expect(titles('filiallarin satisi')[0][1]).toHaveLength(3);
    expect(titles('olist sabail')).toEqual([]);
  });
});

it('says which dashboards show an analysis before it is deleted', () => {
  const named = (...names) => names.map((title) => ({ title }));
  expect(usedOn([])).toBe('');
  expect(usedOn(named('Sales'))).toMatch(/on the dashboard “Sales”\./);
  expect(usedOn(named('A', 'B'))).toMatch(/dashboards “A” and “B”\./);
  expect(usedOn(named('A', 'B', 'C', 'D', 'E'))).toMatch(/“A”, “B”, “C” and 2 more\./);
});
