import { useState } from 'react';

import { relativeDay, statusInfo } from './format';
import { CheckIcon, CloseIcon, DatabaseIcon, LogoIcon, PlusIcon, TrashIcon } from './icons';
import StatusPill from './StatusPill';

const WORKING = new Set(['pending', 'running', 'awaiting_approval']);

/**
 * Left column: new question, the run history (each opens and replays a past run) and the
 * data sources. Picking a data source chooses the dataset new questions are asked about.
 */
export default function Sidebar({
  runs, activeRunId, health, datasets, dataset, onPickDataset, open, onClose, onSelect, onNew, onDelete,
}) {
  const [confirmId, setConfirmId] = useState(null); // the run whose "Delete?" question is open
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState(null);

  const askDelete = (id) => {
    setConfirmId(id);
    setDeleteError(null);
  };
  const confirmDelete = async (id) => {
    setDeleting(true);
    setDeleteError(null);
    try {
      await onDelete(id);
      setConfirmId(null);
    } catch (err) {
      setDeleteError(
        err.status === 401 ? 'Deleting needs the access code. Ask a question first and unlock.' : err.message,
      );
    } finally {
      setDeleting(false);
    }
  };

  const groups = [];
  for (const run of runs) {
    const day = relativeDay(run.created_at);
    if (groups.at(-1)?.day !== day) groups.push({ day, runs: [] });
    groups.at(-1).runs.push(run);
  }
  const datasetName = Object.fromEntries(datasets.map((d) => [d.id, d.name]));

  return (
    <aside className={`side ${open ? 'is-open' : ''}`} aria-label="Run history">
      <div className="side-top">
        <div className="logo" aria-hidden="true">
          <LogoIcon size={19} />
        </div>
        <div className="side-title">AI Analytics</div>
        <button type="button" className="icon-btn only-drawer" onClick={onClose} aria-label="Close menu">
          <CloseIcon />
        </button>
      </div>
      <div className="side-new">
        <button type="button" className="btn btn-soft btn-block" onClick={onNew}>
          <PlusIcon size={18} />
          New question
        </button>
      </div>

      <nav className="side-list">
        {runs.length === 0 && <p className="side-empty">Your questions appear here.</p>}
        {groups.map((group) => (
          <div key={group.day}>
            <div className="label side-day">{group.day}</div>
            {group.runs.map((run) => (
              <div key={run.id} className="hist-row">
                <button
                  type="button"
                  className={`hist ${run.id === activeRunId ? 'is-active' : ''}`}
                  onClick={() => onSelect(run.id)}
                  aria-current={run.id === activeRunId ? 'true' : undefined}
                  title={run.question}
                >
                  <span className="hist-q">{run.question}</span>
                  <span className="hist-meta">
                    <StatusPill status={run.status} label={historyLabel(run.status)} />
                    {datasets.length > 1 && <span className="hist-ds">{datasetName[run.dataset] ?? run.dataset}</span>}
                  </span>
                </button>
                {confirmId === run.id ? (
                  <div className="hist-confirm" role="group" aria-label="Delete this run?">
                    <span>Delete this run?</span>
                    <button
                      type="button"
                      className="btn btn-small btn-danger"
                      disabled={deleting}
                      onClick={() => confirmDelete(run.id)}
                    >
                      Delete
                    </button>
                    <button type="button" className="btn btn-small" disabled={deleting} onClick={() => askDelete(null)}>
                      Cancel
                    </button>
                    {deleteError && (
                      <p className="hist-error" role="alert">
                        {deleteError}
                      </p>
                    )}
                  </div>
                ) : (
                  !WORKING.has(run.status) && (
                    <button
                      type="button"
                      className="icon-btn hist-del"
                      onClick={() => askDelete(run.id)}
                      aria-label="Delete run"
                      title="Delete run"
                    >
                      <TrashIcon size={16} />
                    </button>
                  )
                )}
              </div>
            ))}
          </div>
        ))}
      </nav>

      <div className="side-sources">
        <div className="label" id="sources-label">
          Data sources
        </div>
        <div className="source-list" role="radiogroup" aria-labelledby="sources-label">
          {datasets.map((item) => {
            const selected = item.id === dataset?.id;
            return (
              <button
                key={item.id}
                type="button"
                role="radio"
                aria-checked={selected}
                className={`source source-pick ${selected ? 'is-selected' : ''}`}
                onClick={() => onPickDataset(item.id)}
                title={item.description}
              >
                <span className="mini-tile" aria-hidden="true">
                  <DatabaseIcon size={14} />
                </span>
                <span className="source-name">
                  {item.name}
                  <SourceState check={health?.checks?.[`dataset_${item.id}`]} checked={Boolean(health)} />
                </span>
                {selected && <CheckIcon size={16} className="source-check" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
        <div className="source is-soon">
          <span className="mini-tile is-muted" aria-hidden="true">
            <PlusIcon size={14} />
          </span>
          <span className="source-name">
            Excel / CSV file
            <span className="source-state">Coming soon</span>
          </span>
        </div>
      </div>
    </aside>
  );
}

function historyLabel(status) {
  if (status === 'awaiting_approval') return 'Needs you';
  if (status === 'running' || status === 'pending') return 'Working';
  return statusInfo(status).label;
}

function SourceState({ check, checked }) {
  if (!checked) return <span className="source-state">Checking…</span>;
  const ok = check?.status === 'ok';
  return (
    <span className={`source-state ${ok ? 'is-ok' : 'is-bad'}`}>
      <i aria-hidden="true" />
      {ok ? 'Connected' : 'Not reachable'}
    </span>
  );
}
