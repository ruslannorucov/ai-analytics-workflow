// Charts of a report, as plain data for Chart.js: the same rules as the PDF
// (backend/app/reports/charts.py), so the screen, the PNG and the PDF agree.
// Every value comes from the run's stored query rows; nothing here computes a number.

export const BAR_ROWS = 15; // bars beyond this are left out (the source line says so)
export const MAX_CHARTS = 4; // backend: app/reports/edits.py MAX_EDIT_CHARTS
export const CHART_TYPES = [
  { id: 'line', label: 'Line' },
  { id: 'bar', label: 'Bars' },
  { id: 'hbar', label: 'Horizontal bars' },
];

export const MAX_LINES = 5; // of a line per category: more cannot be told apart

const ISO_DAY = /^(\d{4}-\d{2}-\d{2})([T ].*)?$/;

/** The rows a chart can use: up to 400 kept for charts, else the sample. */
export const queryRows = (query) => (query?.chart_rows?.length ? query.chart_rows : query?.sample_rows ?? []);

/** The query a chart draws from (names match without regard to case, as on the server). */
export function chartQuery(chart, analysis) {
  const name = chart.query.trim().toLowerCase();
  return analysis?.queries?.find((q) => q.purpose.trim().toLowerCase() === name) ?? null;
}

const isNumber = (value) => typeof value === 'number' && Number.isFinite(value);

/** Columns whose values are all numbers (empty cells aside): the ones a chart can draw. */
export function numberColumns(query) {
  const rows = queryRows(query);
  return (query?.columns ?? []).filter((column) => {
    const values = rows.map((row) => row[column]).filter((v) => v !== null && v !== undefined);
    return values.length > 0 && values.every(isNumber);
  });
}

/** "2018-03-01" -> "2018-03" when every label is the first of a month, "2018-03-05" for days. */
export function axisLabels(values) {
  const text = values.map((v) => (v === null || v === undefined ? '' : String(v)));
  const days = text.map((t) => ISO_DAY.exec(t)?.[1]);
  if (text.length === 0 || days.some((d) => !d)) return text;
  return days.every((d) => d.endsWith('-01')) ? days.map((d) => d.slice(0, 7)) : days;
}

const PERIOD = /^\d{4}-\d{2}/;
const present = (value) => value !== null && value !== undefined;

/** A column of names: not of numbers, dates or periods. */
function isCategory(values) {
  const known = values.filter(present);
  return known.length > 0 && known.every((v) => typeof v === 'string') && !known.every((v) => PERIOD.test(v));
}

const groupOf = (row, columns) => columns.map((c) => (present(row[c]) && row[c] !== '' ? String(row[c]) : '(empty)')).join(', ');

/**
 * The columns whose categories make the dates of a line chart repeat, e.g. ['branch'] for sales by
 * month and branch: each category gets its own line. Empty: every date has one row, or no text
 * column explains the repeats.
 */
export function splitColumns(chart, query) {
  const rows = queryRows(query);
  const different = (key) => new Set(rows.map(key)).size === rows.length;
  if (chart.type !== 'line' || different((row) => row[chart.x])) return [];
  const texts = (query?.columns ?? []).filter(
    (c) => c !== chart.x && !chart.y.includes(c) && isCategory(rows.map((row) => row[c])));
  return [...texts.map((c) => [c]), texts].find(
    (columns) => columns.length > 0 && different((row) => JSON.stringify([row[chart.x], groupOf(row, columns)]))) ?? [];
}

/** With a line per category: the value column, its benchmark, and the columns there is no room for. */
function splitValues(chart) {
  const benchmark = chart.y.length > 1 && chart.y.includes(chart.benchmark) ? chart.benchmark : null;
  const [value, ...others] = chart.y.filter((c) => c !== benchmark);
  return { value, benchmark, others };
}

/** Each value once: dates and numbers ascending, anything else as it came. */
function inOrder(values) {
  const once = [...new Set(values)];
  if (once.every(isNumber)) return once.sort((a, b) => a - b);
  return once.every((v) => typeof v === 'string' && PERIOD.test(v)) ? once.sort() : once;
}

const byName = (a, b) => {
  const [x, y] = [a.toLowerCase(), b.toLowerCase()];
  if (x !== y) return x < y ? -1 : 1;
  return a < b ? -1 : 1;
};

/** One line per category; `color` is its place in the palette, and a benchmark has the colour of its category. */
function linesPerCategory(chart, rows, by) {
  const { value, benchmark } = splitValues(chart);
  const cells = new Map();
  rows.forEach((row) => {
    const name = groupOf(row, by);
    if (!cells.has(name)) cells.set(name, new Map());
    cells.get(name).set(row[chart.x], row);
  });
  const size = (name) => [...cells.get(name).values()].reduce((sum, row) => sum + Math.abs(isNumber(row[value]) ? row[value] : 0), 0);
  // The largest ones, then by name: a line keeps its colour when the numbers change.
  const names = [...cells.keys()].sort(byName);
  const kept = new Set([...names].sort((a, b) => size(b) - size(a)).slice(0, MAX_LINES));
  const periods = inOrder(rows.map((row) => row[chart.x]));
  const values = (name, column) => periods.map((x) => {
    const found = cells.get(name).get(x)?.[column];
    return isNumber(found) ? found : null;
  });
  const series = names.filter((name) => kept.has(name)).flatMap((name, color) => [
    { name, values: values(name, value), color, dashed: false },
    ...(benchmark
      ? [{ name: `${name}, ${humanizeColumn(benchmark).toLowerCase()}`, values: values(name, benchmark), color, dashed: true }]
      : []),
  ]);
  return { periods, series };
}

/**
 * The labels and series of one chart, and how many rows the result has in all. `periods`: the
 * value of the x column behind each label. `by`: the columns with the categories, when each
 * has its own line.
 */
export function chartSeries(chart, query) {
  const all = queryRows(query);
  const rows = chart.type === 'line' ? all : all.slice(0, BAR_ROWS);
  const counts = { rows, shown: rows.length, total: Math.max(query?.row_count ?? 0, all.length) };
  const by = splitColumns(chart, query);
  if (by.length > 0) {
    const { periods, series } = linesPerCategory(chart, rows, by);
    return { ...counts, labels: axisLabels(periods), periods, series, by };
  }
  const periods = rows.map((row) => row[chart.x]);
  return {
    ...counts,
    labels: axisLabels(periods),
    periods,
    series: chart.y.map((column, color) => ({
      name: humanizeColumn(column),
      values: rows.map((row) => (isNumber(row[column]) ? row[column] : null)),
      color,
      dashed: chart.type === 'line' && chart.y.length > 1 && column === chart.benchmark,
    })),
    by,
  };
}

/** What a chart with a line per category leaves out, for a dashboard card, which has no source line. */
export function leftOutNote(chart, query) {
  const by = splitColumns(chart, query);
  if (by.length === 0) return null;
  const { others } = splitValues(chart);
  const groups = new Set(queryRows(query).map((row) => groupOf(row, by))).size;
  return [
    groups > MAX_LINES ? `Lines: the ${MAX_LINES} largest of ${groups}.` : null,
    others.length > 0 ? `Not drawn: ${others.map(humanizeColumn).join(', ')}.` : null,
  ].filter(Boolean).join(' ') || null;
}

/** The source line under a chart, as in the PDF. */
export function sourceLine(chart, query) {
  const { rows: used, by, shown, total } = chartSeries(chart, query);
  const rows = shown < total ? `first ${shown} of ${total.toLocaleString('en-US')} rows` : `${total.toLocaleString('en-US')} rows`;
  const source = `Source: ${query.purpose} (${rows}).`;
  if (by.length === 0) return `${source} Values: ${chart.y.map(humanizeColumn).join(', ')}.`;
  const { value, benchmark, others } = splitValues(chart);
  const groups = new Set(used.map((row) => groupOf(row, by))).size;
  const most = groups > MAX_LINES ? `, the ${MAX_LINES} largest of ${groups}` : '';
  const per = by.map((c) => humanizeColumn(c).toLowerCase()).join(' and ');
  return `${source} Values: ${humanizeColumn(value)}, one line per ${per}${most}.${
    benchmark ? ` Dashed: ${humanizeColumn(benchmark)}.` : ''}${
    others.length > 0 ? ` Not drawn: ${others.map(humanizeColumn).join(', ')}.` : ''}`;
}

/** 1250 -> "1.3K", 2500000 -> "2.5M": short value-axis labels. */
export function shortNumber(value) {
  const size = Math.abs(value);
  for (const [limit, suffix] of [[1e9, 'B'], [1e6, 'M'], [1e3, 'K']]) {
    if (size >= limit) return `${+(value / limit).toFixed(1)}${suffix}`;
  }
  return `${+value.toFixed(2)}`;
}

export function humanizeColumn(name) {
  const text = name.replace(/_/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** A first chart for a query (for "Add chart"): the first label column against the first number column. */
export function newChart(query) {
  const numbers = numberColumns(query);
  const x = query.columns.find((c) => !numbers.includes(c)) ?? query.columns[0];
  const y = numbers.find((c) => c !== x);
  if (!y) return null;
  const dates = axisLabels(queryRows(query).map((row) => row[x])).every((t) => /^\d{4}-\d{2}/.test(t));
  return {
    query: query.purpose,
    type: dates ? 'line' : queryRows(query).length > 12 ? 'hbar' : 'bar',
    x,
    y: [y],
    title: `${humanizeColumn(y)} by ${humanizeColumn(x)}`,
    caption: '',
  };
}

/** The chart after an edit: a benchmark needs a line chart, and another line to compare with. */
export const fitBenchmark = (chart) => (
  chart.benchmark && (chart.type !== 'line' || chart.y.length < 2 || !chart.y.includes(chart.benchmark))
    ? { ...chart, benchmark: null } : chart);

/** Whether a chart differs from every chart the agents made (shown as "Edited"). */
export function isEdited(chart, original) {
  const key = (c) => JSON.stringify([c.query, c.type, c.x, c.y, c.title, c.caption ?? '', c.colors ?? null, c.benchmark ?? null]);
  return !original.some((o) => key(o) === key(chart));
}

/** The list with item `index` moved one place up (-1) or down (+1). */
export function move(list, index, step) {
  const to = index + step;
  if (to < 0 || to >= list.length) return list;
  const next = [...list];
  [next[index], next[to]] = [next[to], next[index]];
  return next;
}
