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

/** The labels and series of one chart, and how many rows the result has in all. */
export function chartSeries(chart, query) {
  const all = queryRows(query);
  const rows = chart.type === 'line' ? all : all.slice(0, BAR_ROWS);
  return {
    labels: axisLabels(rows.map((row) => row[chart.x])),
    series: chart.y.map((column) => ({ column, values: rows.map((row) => (isNumber(row[column]) ? row[column] : null)) })),
    rows,
    shown: rows.length,
    total: Math.max(query?.row_count ?? 0, all.length),
  };
}

/** The source line under a chart, as in the PDF. */
export function sourceLine(chart, query) {
  const { shown, total } = chartSeries(chart, query);
  const rows = shown < total ? `first ${shown} of ${total.toLocaleString('en-US')} rows` : `${total.toLocaleString('en-US')} rows`;
  return `Source: ${query.purpose} (${rows}). Values: ${chart.y.map(humanizeColumn).join(', ')}.`;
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
