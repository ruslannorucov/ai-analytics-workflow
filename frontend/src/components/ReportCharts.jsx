import { useCallback, useEffect, useRef, useState } from 'react';

import {
  ApiError, getReportCharts, resetReportCharts, saveReportCharts, undoReportCharts,
} from '../api/client';
import {
  CHART_TYPES, MAX_CHARTS, chartQuery, chartSeries, humanizeColumn, isEdited, move, newChart, numberColumns,
  sourceLine,
} from '../state/charts';
import { fitColours, HUES } from '../state/chartColors';
import ChartView from './ChartView';
import { ArrowDownIcon, ArrowUpIcon, DownloadIcon, EditIcon, PlusIcon, TrashIcon, UndoIcon } from './icons';

const EDIT_LOCKED = 'Editing this demo needs the access code. Start an analysis once to enter it.';

/**
 * The charts of a run's report as the server keeps them (with people's edits), and how
 * to change them. revision: changes when the chat saved new charts, to read them again.
 */
function useReportCharts(runId, revision) {
  const [data, setData] = useState(null); // { charts, original, version }
  const [error, setError] = useState(null);
  useEffect(() => {
    if (!runId) return undefined; // between tabs there is no run yet
    let live = true;
    setError(null);
    getReportCharts(runId)
      .then((value) => live && setData({ ...value, runId }))
      .catch((exc) => live && setError(exc.message));
    return () => {
      live = false;
    };
  }, [runId, revision]);

  const act = useCallback(async (call) => {
    setError(null);
    try {
      setData({ ...(await call()), runId });
      return true;
    } catch (exc) {
      setError(exc instanceof ApiError && exc.status === 401 ? EDIT_LOCKED : exc.message);
      if (exc instanceof ApiError && exc.status === 409) {
        const fresh = await getReportCharts(runId).catch(() => null);
        setData(fresh && { ...fresh, runId });
      }
      return false;
    }
  }, [runId]);

  return {
    data,
    error,
    save: (charts) => act(() => saveReportCharts(runId, charts, data.version)),
    undo: () => act(() => undoReportCharts(runId)),
    reset: () => act(() => resetReportCharts(runId)),
  };
}

const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'chart';

/**
 * The chart as a PNG that stands on its own: title and explanation above, the source
 * below, as in the report (a picture pasted into slides or a message keeps its context).
 */
function figurePng(chartCanvas, title, caption, source) {
  if (!chartCanvas) return null;
  const css = getComputedStyle(document.documentElement);
  const ratio = chartCanvas.width / chartCanvas.clientWidth || 1;
  const pad = 16 * ratio;
  const width = chartCanvas.width + 2 * pad;
  const font = (size, weight = 400) => `${weight} ${size * ratio}px Inter, system-ui, sans-serif`;
  const lines = [[title, font(15, 600), css.getPropertyValue('--tx')], ...(caption ? [[caption, font(13), css.getPropertyValue('--tx')]] : [])];
  const head = pad + lines.length * 22 * ratio;
  const height = head + chartCanvas.height + 30 * ratio;
  const out = document.createElement('canvas');
  out.width = width;
  out.height = height;
  const ctx = out.getContext('2d');
  ctx.fillStyle = css.getPropertyValue('--sf').trim() || '#fff';
  ctx.fillRect(0, 0, width, height);
  ctx.textBaseline = 'top';
  lines.forEach(([text, f, color], i) => {
    ctx.font = f;
    ctx.fillStyle = color.trim() || '#131815';
    ctx.fillText(text, pad, pad + i * 22 * ratio, width - 2 * pad);
  });
  ctx.drawImage(chartCanvas, pad, head + 6 * ratio);
  ctx.font = font(11.5);
  ctx.fillStyle = css.getPropertyValue('--mu').trim() || '#56615b';
  ctx.fillText(source, pad, head + chartCanvas.height + 12 * ratio, width - 2 * pad);
  return out.toDataURL('image/png');
}

/** One figure: its message as title, a sentence to read it by, the chart, the data and the source. */
function Figure({ number, chart, query, edited, onEdit }) {
  const view = useRef(null);
  const [showData, setShowData] = useState(false);
  const source = sourceLine(chart, query);

  const download = () => {
    const picture = figurePng(view.current?.canvas(), `Figure ${number}  ${chart.title}`, chart.caption, source);
    if (!picture) return;
    const link = document.createElement('a');
    link.href = picture;
    link.download = `figure-${number}-${slug(chart.title)}.png`;
    link.click();
  };

  return (
    <figure className="figure">
      <figcaption className="figure-head">
        <div>
          <div className="figure-title">
            <span className="muted">Figure {number}</span> {chart.title}
            {edited && <span className="edited-tag">Edited</span>}
          </div>
          {chart.caption && <p className="small">{chart.caption}</p>}
        </div>
        <div className="figure-tools">
          {onEdit && (
            <button type="button" className="icon-btn" onClick={onEdit} title="Edit this chart" aria-label={`Edit figure ${number}`}>
              <EditIcon size={16} />
            </button>
          )}
          <button type="button" className="icon-btn" onClick={download} title="Download as PNG" aria-label={`Download figure ${number} as PNG`}>
            <DownloadIcon size={16} />
          </button>
        </div>
      </figcaption>
      <ChartView ref={view} chart={chart} query={query} label={`${chart.title}. ${source}`} />
      <div className="figure-foot">
        <span className="muted small">{source}</span>
        <button type="button" className="link-btn small" onClick={() => setShowData((v) => !v)} aria-expanded={showData}>
          {showData ? 'Hide data' : 'Show data'}
        </button>
      </div>
      {showData && <DataTable chart={chart} query={query} />}
    </figure>
  );
}

/** The values behind a chart: its table view (for screen readers, and to read exact numbers). */
function DataTable({ chart, query }) {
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

/** The edit form of one chart: what it shows and how; the values always come from the query. */
// The editor sets one colour; gradients, highlights and positive/negative colours are asked for in the chat.
const CHAT_COLOURS = { by_value: 'Shaded by value', highlight: 'Highlight', diverging: 'Positive and negative' };

function colourChoice(chart) {
  const colors = chart.colors;
  if (!colors) return '';
  if (colors.mode !== 'series') return 'chat';
  return colors.hues?.[0] ?? '';
}

const colourFrom = (value) => (value === '' ? null : { mode: 'series', hues: [value] });

function ChartEditor({ chart, queries, onChange, onMove, onRemove, canMoveUp, canMoveDown }) {
  const query = queries.find((q) => q.purpose === chart.query) ?? queries[0];
  const numbers = numberColumns(query);
  // Colours the chart can no longer show after an edit go back to the default, so the save is accepted.
  const set = (patch) => onChange(fitColours({ ...chart, ...patch }, chart));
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
      <div className="actions">
        <button type="button" className="btn btn-small" onClick={() => onMove(-1)} disabled={!canMoveUp}>
          <ArrowUpIcon size={14} /> Move up
        </button>
        <button type="button" className="btn btn-small" onClick={() => onMove(1)} disabled={!canMoveDown}>
          <ArrowDownIcon size={14} /> Move down
        </button>
        <button type="button" className="btn btn-small" onClick={onRemove}>
          <TrashIcon size={14} /> Remove chart
        </button>
      </div>
    </div>
  );
}

/**
 * The figures of a report. Editing works on a draft: Save stores it as a new version of
 * the report (checked by the server against the stored rows), Undo and Reset go back.
 * The PDF and every later export show the saved version.
 */
export default function ReportCharts({ runId, analysis, editable, revision = 0 }) {
  const { data: loaded, error, save, undo, reset } = useReportCharts(runId, revision);
  const data = loaded?.runId === runId ? loaded : null; // never another tab's charts
  const [draft, setDraft] = useState(null); // charts being edited, or null
  const [open, setOpen] = useState(null); // index of the chart whose editor is open
  useEffect(() => {
    setDraft(null); // another tab, or the chat changed the charts: the draft is gone
    setOpen(null);
  }, [runId, revision]);
  const queries = (analysis?.queries ?? []).filter((q) => newChart(q));

  if (!data) return error ? <p className="muted small">{error}</p> : null;
  const charts = draft ?? data.charts;
  const editing = draft !== null;
  const start = (index) => {
    setDraft(draft ?? data.charts);
    setOpen(index);
  };
  const change = (index, chart) => setDraft(charts.map((c, i) => (i === index ? chart : c)));
  const add = () => {
    const chart = newChart(queries[0]);
    setDraft([...charts, chart]);
    setOpen(charts.length);
  };
  const finish = async () => {
    if (await save(charts)) {
      setDraft(null);
      setOpen(null);
    }
  };

  return (
    <section className="stack" aria-label="Figures">
      {charts.map((chart, index) => {
        const query = chartQuery(chart, analysis);
        if (!query) return null;
        return (
          <div key={`${index}-${chart.query}`} className={open === index ? 'figure-editing' : undefined}>
            <Figure
              number={index + 1}
              chart={chart}
              query={query}
              edited={isEdited(chart, data.original)}
              onEdit={editable ? () => (open === index ? setOpen(null) : start(index)) : null}
            />
            {open === index && (
              <ChartEditor
                chart={chart}
                queries={queries}
                onChange={(next) => change(index, next)}
                onMove={(step) => {
                  setDraft(move(charts, index, step));
                  setOpen(index + step);
                }}
                onRemove={() => {
                  setDraft(charts.filter((_, i) => i !== index));
                  setOpen(null);
                }}
                canMoveUp={index > 0}
                canMoveDown={index < charts.length - 1}
              />
            )}
          </div>
        );
      })}

      {editable && (
        <div className="edit-bar">
          {editing ? (
            <>
              <span className="small">Unsaved changes to the charts</span>
              <button type="button" className="btn btn-small btn-primary" onClick={finish}>Save</button>
              <button type="button" className="btn btn-small" onClick={() => { setDraft(null); setOpen(null); }}>Cancel</button>
            </>
          ) : (
            data.version > 0 && (
              <>
                <span className="small muted">Charts edited · version {data.version}</span>
                <button type="button" className="btn btn-small" onClick={undo}>
                  <UndoIcon size={14} /> Undo
                </button>
                <button type="button" className="btn btn-small" onClick={reset}>Reset to original</button>
              </>
            )
          )}
          {charts.length < MAX_CHARTS && queries.length > 0 && (
            <button type="button" className="btn btn-small" onClick={add}>
              <PlusIcon size={14} /> Add chart
            </button>
          )}
        </div>
      )}
      {error && <p className="small tone-text-wait" role="alert">{error}</p>}
    </section>
  );
}
