import { useEffect, useState } from 'react';

import { addDashboardCard, listResults, removeDashboardCard } from '../api/client';
import { findResults } from '../state/dashboard';
import Dialog from './Dialog';
import { formatDay, formatMetric, NEEDS_CODE } from './format';
import { CheckIcon, ChartIcon, EditIcon, PlusIcon, SparkIcon } from './icons';

/**
 * "Add chart" of a dashboard: the charts and key numbers of finished analyses, of every data
 * source, with a search. Choosing one adds it at once and the window stays open for more;
 * Undo takes it off again. When what is needed does not exist yet: a new analysis.
 * onDescribe: several at once, from a written brief.
 * analysisId: offer only the results of this analysis (it was started for the dashboard).
 */
export default function AddChartDialog({ dashboard, analysisId = null, onNewAnalysis, onDescribe, onChanged, onOpen, onClose }) {
  const [results, setResults] = useState(null); // GET /dashboards/{id}/results
  const [search, setSearch] = useState('');
  const [added, setAdded] = useState({}); // key of an item -> its new card, for Undo
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let current = true;
    listResults(dashboard.id, analysisId)
      .then((page) => current && setResults(page))
      .catch((err) => current && setError(err.message));
    return () => {
      current = false;
    };
  }, [dashboard.id, analysisId]);

  const act = async (key, call) => {
    setBusy(true);
    setError(null);
    try {
      const cardId = await call();
      setAdded((cards) => ({ ...cards, [key]: cardId }));
      onChanged();
    } catch (err) {
      setError(err.status === 401 ? NEEDS_CODE : err.message);
    } finally {
      setBusy(false);
    }
  };
  const add = (item) => act(item.key, async () => (await addDashboardCard(dashboard.id, item.card)).id);
  const undo = (item) => act(item.key, async () => {
    await removeDashboardCard(dashboard.id, added[item.key]);
    return null;
  });

  const found = results && findResults(results.items, search);
  return (
    <Dialog wide title={`Add to ${dashboard.title}`} onClose={onClose}
      subtitle={analysisId ? 'The results of this analysis' : 'A result of an analysis, from any data source'}>
      {onNewAnalysis && (
        <button type="button" className="pick pick-new" onClick={onNewAnalysis}>
          <span className="row-gap"><SparkIcon size={16} /> New analysis</span>
          <span className="muted small pick-hint">Its results are offered to this dashboard when it finishes</span>
        </button>
      )}
      {onDescribe && (
        <button type="button" className="pick pick-new" onClick={onDescribe}>
          <span className="row-gap"><EditIcon size={16} /> Describe what you need</span>
          <span className="muted small pick-hint">Several charts at once, from a short brief</span>
        </button>
      )}
      {!analysisId && results?.items.length > 0 && (
        <input type="search" className="field" value={search} autoFocus aria-label="Search the results"
          placeholder="Search by chart, analysis or data source" onChange={(event) => setSearch(event.target.value)} />
      )}
      {error && <p className="error-text small" role="alert">{error}</p>}
      {!results && !error && <p className="muted small" role="status">Loading the results…</p>}
      {results?.items.length === 0 && (
        <p className="muted small">
          {analysisId ? 'This analysis has no chart or key number to add.' : 'No finished analysis yet. Start one: its charts appear here.'}
        </p>
      )}
      {results?.items.length > 0 && found.length === 0 && <p className="muted small" role="status">Nothing fits “{search}”.</p>}
      {found?.length > 0 && (
        <div className="result-list">
          {found.map(({ run, items }) => (
            <section key={run.run_id} aria-label={run.question ?? run.analysis_title}>
              <h3>{run.analysis_title}</h3>
              {run.question && <p className="small">{run.question}</p>}
              <p className="muted small">{run.dataset_name} · {formatDay(run.data_at)}</p>
              <ul className="pick-list">
                {items.map((item) => (
                  <li key={item.key}>
                    <Result item={item} cardId={added[item.key]} busy={busy} onAdd={() => add(item)} onUndo={() => undo(item)} />
                  </li>
                ))}
              </ul>
            </section>
          ))}
          {results.more && (
            <p className="muted small">Older results are not listed here. Open their analysis and use “Add to dashboard” there.</p>
          )}
        </div>
      )}
      {onOpen && Object.values(added).some(Boolean) && (
        <div className="actions">
          <button type="button" className="btn btn-small btn-primary" onClick={onOpen}>Open dashboard</button>
        </div>
      )}
    </Dialog>
  );
}

/** One chart or number. cardId: its new card; null: added and undone; undefined: not touched here. */
function Result({ item, cardId, busy, onAdd, onUndo }) {
  const what = (
    <span className="row-gap">
      {item.metric ? <b className="pick-number">{formatMetric(item.metric)}</b> : <ChartIcon size={16} className="pick-icon" />}
      <span>{item.title}</span>
    </span>
  );
  if (cardId) {
    return (
      <div className="pick is-static">
        {what}
        <span className="pick-state" role="status">
          <CheckIcon size={16} className="tone-text-ok" /> Added
          <button type="button" className="link-btn small" disabled={busy} onClick={onUndo}>Undo</button>
        </span>
      </div>
    );
  }
  if (item.added) {
    return (
      <div className="pick is-static">
        {what}
        <span className="pick-state muted">On the dashboard</span>
      </div>
    );
  }
  return (
    <button type="button" className="pick" disabled={busy} onClick={onAdd}>
      {what}
      <span className="pick-state pick-new"><PlusIcon size={15} /> Add</span>
    </button>
  );
}
