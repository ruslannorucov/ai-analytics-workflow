import { useCallback, useEffect, useRef, useState } from 'react';

import {
  ApiError, getReportCharts, resetReportCharts, saveReportCharts, undoReportCharts,
} from '../api/client';
import { MAX_CHARTS, chartQuery, isEdited, move, newChart, sourceLine } from '../state/charts';
import { chartCard } from '../state/dashboard';
import { useCanWork } from '../state/session';
import { AddToDashboardButton } from './AddToDashboard';
import ChartEditor from './ChartEditor';
import ChartView from './ChartView';
import DataTable from './DataTable';
import { ArrowDownIcon, ArrowUpIcon, DownloadIcon, EditIcon, PlusIcon, TrashIcon, UndoIcon } from './icons';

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
      setError(exc.message);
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

/**
 * One figure: its message as title, a sentence to read it by, the chart, the data and the source.
 * onEdit null: it cannot be changed (a viewer). runId: the run it can be added to a dashboard from (null while its changes are not saved).
 */
function Figure({ number, chart, query, edited, onEdit, runId }) {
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
        <div className="figure-actions">
          <button type="button" className="link-btn small" onClick={() => setShowData((v) => !v)} aria-expanded={showData}>
            {showData ? 'Hide data' : 'Show data'}
          </button>
          {runId && <AddToDashboardButton card={chartCard(runId, chart)} label={chart.title} />}
        </div>
      </div>
      {showData && <DataTable chart={chart} query={query} />}
    </figure>
  );
}

/**
 * The figures of a report. Editing works on a draft: Save stores it as a new version of
 * the report (checked by the server against the stored rows), Undo and Reset go back.
 * The PDF and every later export show the saved version.
 */
export default function ReportCharts({ runId, analysis, revision = 0 }) {
  const canWork = useCanWork();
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
  const moveChart = (index, step) => {
    setDraft(move(charts, index, step));
    setOpen(index + step);
  };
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
              onEdit={canWork ? () => (open === index ? setOpen(null) : start(index)) : null}
              runId={editing ? null : runId}
            />
            {open === index && (
              <ChartEditor
                chart={chart}
                queries={queries}
                onChange={(next) => change(index, next)}
              >
                <div className="actions">
                  <button type="button" className="btn btn-small" onClick={() => moveChart(index, -1)} disabled={index === 0}>
                    <ArrowUpIcon size={14} /> Move up
                  </button>
                  <button type="button" className="btn btn-small" onClick={() => moveChart(index, 1)}
                    disabled={index === charts.length - 1}>
                    <ArrowDownIcon size={14} /> Move down
                  </button>
                  <button type="button" className="btn btn-small" onClick={() => {
                    setDraft(charts.filter((_, i) => i !== index));
                    setOpen(null);
                  }}>
                    <TrashIcon size={14} /> Remove chart
                  </button>
                </div>
              </ChartEditor>
            )}
          </div>
        );
      })}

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
              {canWork && (
                <>
                  <button type="button" className="btn btn-small" onClick={undo}>
                    <UndoIcon size={14} /> Undo
                  </button>
                  <button type="button" className="btn btn-small" onClick={reset}>Reset to original</button>
                </>
              )}
            </>
          )
        )}
        {canWork && charts.length < MAX_CHARTS && queries.length > 0 && (
          <button type="button" className="btn btn-small" onClick={add}>
            <PlusIcon size={14} /> Add chart
          </button>
        )}
      </div>
      {error && <p className="small tone-text-wait" role="alert">{error}</p>}
    </section>
  );
}
