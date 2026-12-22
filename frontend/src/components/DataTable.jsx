import { chartSeries, humanizeColumn } from '../state/charts';

/** The values behind a chart: its table view (for screen readers, and to read exact numbers). */
export default function DataTable({ chart, query }) {
  const { labels, series } = chartSeries(chart, query);
  return (
    <div className="data-table-wrap">
      <table className="kv-table">
        <thead>
          <tr>
            <th>{humanizeColumn(chart.x)}</th>
            {series.map((s) => (
              <th key={s.column} className="num">{humanizeColumn(s.column)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {labels.map((label, i) => (
            <tr key={`${label}-${i}`}>
              <td>{label}</td>
              {series.map((s) => (
                <td key={s.column} className="num">{s.values[i] === null ? '' : s.values[i].toLocaleString('en-US')}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
