import { useCallback, useEffect, useState } from 'react';

import { getDashboard, renameDashboard } from '../api/client';
import { sourceLine } from '../state/charts';
import { cardGroups, summary } from '../state/dashboard';
import ChartView from './ChartView';
import DataTable from './DataTable';
import { formatDay, formatMetric, humanize, NEEDS_CODE } from './format';
import Header from './Header';
import { ChartIcon, PlusIcon } from './icons';
import { Notice } from './Notice';

/**
 * An open dashboard: nothing but its cards. The server says where each card goes: key
 * numbers on top, time series over the full width, other charts two in a row. A card is a
 * stored result, so the page opens without a query; it names its data source and leads to
 * the analysis behind it (onAnalysis(analysisId, runId)).
 */
export default function DashboardPage({ id, title, theme, onTheme, onMenu, onAnalysis, onNewAnalysis, onChanged }) {
  const [view, setView] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true;
    setError(null);
    getDashboard(id)
      .then((loaded) => current && setView(loaded))
      .catch((err) => current && setError(err));
    return () => {
      current = false;
    };
  }, [id, attempt]);

  const rename = useCallback(
    async (name) => {
      try {
        setView(await renameDashboard(id, name));
      } catch (err) {
        throw err.status === 401 ? new Error(NEEDS_CODE) : err;
      }
      onChanged();
    },
    [id, onChanged],
  );

  const gone = error?.status === 404 || error?.status === 422; // 422: a link to a dashboard of an older version
  const { numbers, charts } = cardGroups(view?.cards ?? []);
  return (
    <main className="main">
      <Header title={view?.title ?? title ?? 'Dashboard'} section="Dashboards" theme={theme} onTheme={onTheme}
        onMenu={onMenu} onRename={view ? rename : null} />
      <div className="main-scroll">
        <div className="dash">
          {gone && <Notice tone="bad">This dashboard does not exist or was deleted.</Notice>}
          {error && !gone && (
            <Notice tone="bad">
              {error.message}{' '}
              <button type="button" className="link-btn" onClick={() => setAttempt((n) => n + 1)}>Try again</button>
            </Notice>
          )}
          {!view && !error && <p className="muted" role="status">Loading the dashboard…</p>}
          {view?.cards.length === 0 && <Empty onNewAnalysis={onNewAnalysis} />}
          {view?.cards.length > 0 && <p className="muted small">{summary(view.cards)}</p>}
          {numbers.length > 0 && (
            <section className="dash-numbers" aria-label="Key numbers">
              {numbers.map((card) => <NumberCard key={card.id} card={card} onAnalysis={onAnalysis} />)}
            </section>
          )}
          {charts.length > 0 && (
            <section className="dash-charts" aria-label="Charts">
              {charts.map((card) => <ChartCard key={card.id} card={card} onAnalysis={onAnalysis} />)}
            </section>
          )}
        </div>
      </div>
    </main>
  );
}

function Empty({ onNewAnalysis }) {
  return (
    <section className="dash-empty">
      <div className="welcome-icon" aria-hidden="true"><ChartIcon size={26} /></div>
      <h2>This dashboard is empty</h2>
      <p className="muted">
        Open a finished analysis and press <b>Add to dashboard</b> under a chart, or the plus beside a key number.
      </p>
      <button type="button" className="btn btn-primary" onClick={onNewAnalysis}>
        <PlusIcon size={18} /> New analysis
      </button>
    </section>
  );
}

function NumberCard({ card, onAnalysis }) {
  const { metric } = card;
  return (
    <article className="dash-card">
      <div className="muted small">{metric.description || humanize(metric.name)}</div>
      <div className="dash-value">
        {formatMetric(metric)}
        {metric.unit && metric.unit !== '%' && <span className="dash-unit"> {metric.unit}</span>}
      </div>
      <Origin card={card} onAnalysis={onAnalysis} />
    </article>
  );
}

function ChartCard({ card, onAnalysis }) {
  const [showData, setShowData] = useState(false);
  const { chart, query } = card;
  return (
    <article className={`dash-card dash-chart is-${card.size}`}>
      <div>
        <h3>{chart.title}</h3>
        {chart.caption && <p className="muted small">{chart.caption}</p>}
      </div>
      <ChartView chart={chart} query={query} label={`${chart.title}. ${sourceLine(chart, query)}`} />
      <Origin card={card} onAnalysis={onAnalysis}>
        <button type="button" className="link-btn small" onClick={() => setShowData((v) => !v)} aria-expanded={showData}>
          {showData ? 'Hide data' : 'Show data'}
        </button>
      </Origin>
      {showData && <DataTable chart={chart} query={query} />}
    </article>
  );
}

/** Where a card comes from: its data source, the day its numbers were calculated, its analysis. */
function Origin({ card, onAnalysis, children }) {
  return (
    <div className="dash-origin small">
      <span className="muted" title="Data source, and when the numbers were calculated">
        {card.dataset_name} · {formatDay(card.data_at)}
      </span>
      <span className="dash-links">
        {children}
        {card.analysis_title === null ? (
          <span className="muted">Analysis deleted</span>
        ) : (
          <button type="button" className="link-btn small" title={card.analysis_title}
            onClick={() => onAnalysis(card.analysis_id, card.run_id)}>
            Open analysis
          </button>
        )}
      </span>
    </div>
  );
}
