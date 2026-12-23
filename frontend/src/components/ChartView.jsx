import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react';

import { pointColors, seriesColors } from '../state/chartColors';
import { chartSeries, humanizeColumn, shortNumber } from '../state/charts';
import { Chart, cssVar, SERIES, useThemeName } from './chartTheme';

const MARKER_ROWS = 40; // up to this many points a line shows its dots

/** Fills the canvas with the card colour first, so a downloaded PNG is not transparent. */
const background = {
  id: 'surface',
  beforeDraw(chart, _args, options) {
    const { ctx, width, height } = chart;
    ctx.save();
    ctx.fillStyle = options.color;
    ctx.fillRect(0, 0, width, height);
    ctx.restore();
  },
};

/** Legend entries in the colour and dashes of each line, not of its dots. */
const lineLabels = (chart) => Chart.defaults.plugins.legend.labels.generateLabels(chart).map((label) => {
  const { borderColor, borderDash } = chart.data.datasets[label.datasetIndex];
  return { ...label, strokeStyle: borderColor, lineDash: borderDash, lineWidth: 2 };
});

/** The colour of a bar that is not the selected one. */
const faded = (color) => (/^#[0-9a-f]{6}$/i.test(color) ? `${color}4d` : color);

function config(chart, query, theme, picked) {
  const { labels, series, rows } = chartSeries(chart, query);
  const colors = seriesColors(chart, SERIES[theme]); // the chart's own colours, else the theme's palette
  const bars = pointColors(chart, rows); // one colour per bar: by value, highlight, positive/negative
  const line = chart.type === 'line' && labels.length > 1; // a filter can leave one month: a single point is easier to read as a bar
  const text = cssVar('--mu') || '#56615b';
  const grid = cssVar('--bd') || '#e1e6e3';
  const at = picked == null ? -1 : rows.findIndex((row) => String(row[chart.x]) === picked);
  const points = (size, large) => (at < 0 ? size : labels.map((_, n) => (n === at ? large : size)));
  const barColors = (color) => (at < 0 ? color : labels.map((_, n) => {
    const own = Array.isArray(color) ? color[n] : color;
    return n === at ? own : faded(own);
  }));
  const horizontal = chart.type === 'hbar';
  const benchmark = line && series.length > 1 ? chart.benchmark : null; // drawn dashed, as in the PDF
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const datasets = series.map((s, i) =>
    line
      ? {
        label: humanizeColumn(s.column),
        data: s.values,
        borderColor: colors[i],
        backgroundColor: colors[i],
        borderWidth: 2,
        borderDash: s.column === benchmark ? [6, 4] : [],
        pointRadius: points(labels.length <= MARKER_ROWS && s.column !== benchmark ? 3 : 0, 7),
        pointHoverRadius: 5,
        pointBorderColor: cssVar('--sf') || '#fff',
        pointBorderWidth: 1,
        tension: 0,
      }
      : {
        label: humanizeColumn(s.column),
        data: s.values,
        backgroundColor: barColors(bars ?? colors[i]),
        borderRadius: 4,
        borderSkipped: 'start', // round only the data end, anchored to the baseline
        maxBarThickness: 36,
      },
  );
  const valueAxis = {
    beginAtZero: true,
    grid: { color: grid, drawTicks: false },
    border: { display: false },
    ticks: { color: text, padding: 6, callback: (v) => shortNumber(Number(v)), maxTicksLimit: 6 },
  };
  const categoryAxis = {
    grid: { display: false },
    border: { color: grid },
    ticks: { color: text, autoSkip: true, maxRotation: 30, maxTicksLimit: horizontal ? undefined : 12 },
  };
  return {
    type: line ? 'line' : 'bar',
    data: { labels, datasets },
    options: {
      indexAxis: horizontal ? 'y' : 'x',
      responsive: true,
      maintainAspectRatio: false,
      animation: reduced ? false : { duration: 300 },
      interaction: { mode: 'index', intersect: false },
      layout: { padding: { left: 4, right: 14, top: 4 } }, // room for the first and last axis labels
      scales: horizontal ? { x: valueAxis, y: categoryAxis } : { x: categoryAxis, y: valueAxis },
      plugins: {
        legend: {
          display: series.length > 1,
          position: 'top',
          align: 'end',
          labels: {
            color: text, usePointStyle: true, boxWidth: 8, boxHeight: 8,
            // With a benchmark the legend shows the lines themselves, one of them dashed.
            ...(benchmark ? { pointStyle: 'line', pointStyleWidth: 24, generateLabels: lineLabels } : {}),
          },
        },
        tooltip: {
          callbacks: {
            label: (item) => `${item.dataset.label}: ${item.raw === null ? 'no value' : Number(item.raw).toLocaleString('en-US')}`,
          },
        },
        surface: { color: cssVar('--sf') || '#ffffff' },
      },
    },
    plugins: [background],
  };
}

/**
 * One chart of a report, drawn with Chart.js from the run's stored rows. The parent can
 * reach its canvas (ref.canvas()) to save it as a picture. The canvas is described for
 * screen readers by `label`.
 *
 * onPick(value): a click on a bar or point, with the value of its x column; picked: the value that is selected.
 */
const ChartView = forwardRef(function ChartView({ chart, query, label, picked = null, onPick = null }, ref) {
  const canvas = useRef(null);
  const instance = useRef(null);
  const theme = useThemeName();
  const pick = useRef(onPick); // a new function does not draw the chart again
  const canPick = Boolean(onPick);
  useEffect(() => {
    pick.current = onPick;
  });

  useEffect(() => {
    const made = config(chart, query, theme, picked);
    if (canPick) {
      const { rows } = chartSeries(chart, query);
      made.options.onClick = (_, items) => items.length > 0 && pick.current?.(rows[items[0].index]?.[chart.x]);
      made.options.onHover = (event, items) => {
        event.native.target.style.cursor = items.length > 0 ? 'pointer' : '';
      };
    }
    instance.current = new Chart(canvas.current, made);
    return () => instance.current?.destroy();
  }, [chart, query, theme, picked, canPick]);

  useImperativeHandle(ref, () => ({ canvas: () => canvas.current }), []);

  const rows = chartSeries(chart, query).labels.length;
  const height = chart.type === 'hbar' ? Math.max(240, rows * 22 + 40) : 260;
  return (
    <div className="chart-box" style={{ height }}>
      <canvas ref={canvas} role="img" aria-label={label} />
    </div>
  );
});

export default ChartView;
