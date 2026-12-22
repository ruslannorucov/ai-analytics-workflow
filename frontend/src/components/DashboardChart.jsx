import { useEffect, useRef } from 'react';

import { shortNumber } from '../state/charts';
import { amount } from '../state/dashboard';
import { Chart, cssVar, SERIES, useThemeName } from './chartTheme';

function config({ labels, tick, values, usual, name, usualName, unit }, theme) {
  const text = cssVar('--mu');
  const grid = cssVar('--bd');
  const [color] = SERIES[theme];
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const line = { borderWidth: 2, tension: 0, pointHoverRadius: 5, pointBorderColor: cssVar('--sf'), pointBorderWidth: 2 };
  const last = values.length - 1;
  const datasets = [
    {
      ...line,
      label: name,
      data: values,
      borderColor: color,
      backgroundColor: color,
      // Without a second line only the newest point is marked: it is the day shown.
      pointRadius: usual ? 0 : values.map((_, i) => (i === last ? 6 : 0)),
    },
  ];
  if (usual) {
    datasets.push({
      ...line, label: usualName, data: usual, borderColor: text, backgroundColor: text, borderDash: [5, 4], pointRadius: 0,
    });
  }
  return {
    type: 'line',
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: reduced ? false : { duration: 300 },
      interaction: { mode: 'index', intersect: false },
      layout: { padding: { right: 12, top: 6 } },
      scales: {
        x: {
          grid: { display: false },
          border: { color: grid },
          ticks: { color: text, autoSkip: false, maxRotation: 0, callback: (_, i) => (tick(i) ? labels[i] : null) },
        },
        y: {
          beginAtZero: true,
          grid: { color: grid, drawTicks: false },
          border: { display: false },
          ticks: { color: text, padding: 6, maxTicksLimit: 5, callback: (v) => shortNumber(Number(v)) },
        },
      },
      plugins: {
        legend: { display: false }, // written above the chart, with the dashes of the line
        tooltip: {
          callbacks: {
            label: (item) =>
              `${item.dataset.label}: ${item.raw == null ? 'no sales recorded' : `${amount(item.raw)} ${unit ?? ''}`}`,
          },
        },
      },
    },
  };
}

/**
 * One line over time on a dashboard, with the usual day as a dashed line when `data.usual`
 * is there. data: { labels, tick(i): whether label i is written, values, usual, name, usualName,
 * unit }. The numbers are also there as a table.
 */
export default function DashboardChart({ data, label }) {
  const canvas = useRef(null);
  const theme = useThemeName();

  useEffect(() => {
    const chart = new Chart(canvas.current, config(data, theme));
    return () => chart.destroy();
  }, [data, theme]);

  return (
    <>
      {data.usual && (
        <p className="dash-legend muted small">
          <span><i aria-hidden="true" /> {data.name}</span>
          <span><i className="is-usual" aria-hidden="true" /> {data.usualName}</span>
        </p>
      )}
      <div className="dash-chart">
        <canvas ref={canvas} role="img" aria-label={label} />
      </div>
      <details className="dash-table">
        <summary>Show as a table</summary>
        <div className="dash-table-box">
          <table>
            <thead>
              <tr>
                <th scope="col" aria-label="When" />
                <th scope="col">{data.name}</th>
                {data.usual && <th scope="col">{data.usualName}</th>}
              </tr>
            </thead>
            <tbody>
              {data.labels.map((name, i) => (
                <tr key={name}>
                  <th scope="row">{name}</th>
                  <td>{amount(data.values[i])}</td>
                  {data.usual && <td>{amount(data.usual[i])}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </>
  );
}
