import {
  BarController, BarElement, CategoryScale, Chart, Filler, Legend, LinearScale, LineController, LineElement,
  PointElement, Tooltip,
} from 'chart.js';
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react';

import { pointColors, seriesColors } from '../state/chartColors';
import { chartSeries, humanizeColumn, shortNumber } from '../state/charts';

Chart.register(
  BarController, BarElement, CategoryScale, Filler, Legend, LinearScale, LineController, LineElement, PointElement,
  Tooltip,
);

// The PDF's colours (backend/app/reports/charts.py) and their dark-mode steps. Both sets
// were checked with the dataviz palette validator (light and dark surface): colour-blind
// separation, lightness band, 3:1 contrast. The legend and axis labels carry identity too.
const SERIES = {
  light: ['#0f7a50', '#f47230', '#257de0'],
  dark: ['#1f9d6a', '#e76624', '#338ced'],
};
const MARKER_ROWS = 40; // up to this many points a line shows its dots

/** The current theme, following <html data-theme> as the theme switch changes it. */
function useThemeName() {
  const read = () => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');
  const [theme, setTheme] = useState(read);
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(read()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => observer.disconnect();
  }, []);
  return theme;
}

const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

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

function config(chart, query, theme) {
  const { labels, series, rows } = chartSeries(chart, query);
  const colors = seriesColors(chart, SERIES[theme]); // the chart's own colours, else the theme's palette
  const bars = pointColors(chart, rows); // one colour per bar: by value, highlight, positive/negative
  const text = cssVar('--mu') || '#56615b';
  const grid = cssVar('--bd') || '#e1e6e3';
  const horizontal = chart.type === 'hbar';
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const datasets = series.map((s, i) =>
    chart.type === 'line'
      ? {
        label: humanizeColumn(s.column),
        data: s.values,
        borderColor: colors[i],
        backgroundColor: colors[i],
        borderWidth: 2,
        pointRadius: labels.length <= MARKER_ROWS ? 3 : 0,
        pointHoverRadius: 5,
        pointBorderColor: cssVar('--sf') || '#fff',
        pointBorderWidth: 1,
        tension: 0,
      }
      : {
        label: humanizeColumn(s.column),
        data: s.values,
        backgroundColor: bars ?? colors[i],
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
    type: chart.type === 'line' ? 'line' : 'bar',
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
          labels: { color: text, usePointStyle: true, boxWidth: 8, boxHeight: 8 },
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
 */
const ChartView = forwardRef(function ChartView({ chart, query, label }, ref) {
  const canvas = useRef(null);
  const instance = useRef(null);
  const theme = useThemeName();

  useEffect(() => {
    instance.current = new Chart(canvas.current, config(chart, query, theme));
    return () => instance.current?.destroy();
  }, [chart, query, theme]);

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
