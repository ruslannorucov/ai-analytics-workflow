import { fitColours, HUES } from '../state/chartColors';
import { CHART_TYPES, fitBenchmark, humanizeColumn, newChart, numberColumns } from '../state/charts';

// The editor sets one colour; gradients, highlights and positive/negative colours are asked for in the chat.
const CHAT_COLOURS = { by_value: 'Shaded by value', highlight: 'Highlight', diverging: 'Positive and negative' };

function colourChoice(chart) {
  const colors = chart.colors;
  if (!colors) return '';
  if (colors.mode !== 'series') return 'chat';
  return colors.hues?.[0] ?? '';
}

const colourFrom = (value) => (value === '' ? null : { mode: 'series', hues: [value] });

/**
 * The edit form of one chart, in a report and on a dashboard: what it shows and how; the
 * values always come from the query. queries: the results it can draw from (a card of a
 * dashboard has one). children: what else can be done with the chart.
 */
export default function ChartEditor({ chart, queries, onChange, children }) {
  const query = queries.find((q) => q.purpose === chart.query) ?? queries[0];
  const numbers = numberColumns(query);
  // Colours the chart can no longer show after an edit go back to the default, so the save is accepted.
  const set = (patch) => onChange(fitBenchmark(fitColours({ ...chart, ...patch }, chart)));
  const pickQuery = (purpose) => {
    const next = queries.find((q) => q.purpose === purpose);
    const fresh = next && newChart(next);
    if (fresh) onChange({ ...fresh, title: chart.title, caption: chart.caption });
  };
  const toggleY = (column) => {
    const y = chart.y.includes(column) ? chart.y.filter((c) => c !== column) : [...chart.y, column].slice(0, 3);
    if (y.length > 0) set({ y });
  };

  return (
    <div className="chart-editor">
      <div className="editor-grid">
        <label>
          <span className="label">Title (the message)</span>
          <input value={chart.title} maxLength={90} onChange={(e) => set({ title: e.target.value })} />
        </label>
        <label>
          <span className="label">Explanation</span>
          <input value={chart.caption ?? ''} maxLength={240} onChange={(e) => set({ caption: e.target.value })} />
        </label>
        {queries.length > 1 && (
          <label>
            <span className="label">Data</span>
            <select value={chart.query} onChange={(e) => pickQuery(e.target.value)}>
              {queries.filter((q) => newChart(q)).map((q) => (
                <option key={q.purpose} value={q.purpose}>{q.purpose}</option>
              ))}
            </select>
          </label>
        )}
        <label>
          <span className="label">Chart type</span>
          <select value={chart.type} onChange={(e) => set({ type: e.target.value })}>
            {CHART_TYPES.map((t) => (
              <option key={t.id} value={t.id}>{t.label}</option>
            ))}
          </select>
        </label>
        <label>
          <span className="label">Colour</span>
          <select value={colourChoice(chart)} onChange={(e) => e.target.value !== 'chat' && set({ colors: colourFrom(e.target.value) })}>
            <option value="">Default</option>
            {colourChoice(chart) === 'chat' && <option value="chat">{CHAT_COLOURS[chart.colors.mode]} (from the chat)</option>}
            {HUES.map((h) => (
              <option key={h} value={h}>{h[0].toUpperCase() + h.slice(1)}</option>
            ))}
          </select>
        </label>
        <label>
          <span className="label">Categories (x)</span>
          <select value={chart.x} onChange={(e) => set({ x: e.target.value, y: chart.y.filter((c) => c !== e.target.value) })}>
            {query.columns.map((c) => (
              <option key={c} value={c}>{humanizeColumn(c)}</option>
            ))}
          </select>
        </label>
        {chart.type === 'line' && chart.y.length > 1 && (
          <label>
            <span className="label">Dashed line (benchmark)</span>
            <select value={chart.benchmark ?? ''} onChange={(e) => set({ benchmark: e.target.value || null })}>
              <option value="">None</option>
              {chart.y.map((c) => (
                <option key={c} value={c}>{humanizeColumn(c)}</option>
              ))}
            </select>
          </label>
        )}
        <fieldset>
          <legend className="label">Values (up to 3, same scale)</legend>
          <div className="chips">
            {numbers.filter((c) => c !== chart.x).map((c) => (
              <button
                type="button"
                key={c}
                className={`chip ${chart.y.includes(c) ? 'is-on' : ''}`}
                aria-pressed={chart.y.includes(c)}
                onClick={() => toggleY(c)}
              >
                {humanizeColumn(c)}
              </button>
            ))}
          </div>
        </fieldset>
      </div>
      {children}
    </div>
  );
}
