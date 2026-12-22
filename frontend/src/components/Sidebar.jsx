import { useState } from 'react';

import { UPLOAD_ACCEPT } from '../state/uploads';
import { isFileDataset } from '../state/workflow';
import { shortDay } from '../state/dashboard';
import { formatNumber, relativeDay, statusInfo } from './format';
import { ChartIcon, CheckIcon, CloseIcon, DatabaseIcon, LogoIcon, PlusIcon, SheetIcon, TrashIcon, UploadIcon } from './icons';
import StatusPill from './StatusPill';

// How the newest calculation ended, when the analysis is shown by an earlier result.
const LAST_PROBLEM = {
  failed: 'Last calculation failed',
  cancelled: 'Last calculation stopped',
  rejected: 'Last calculation rejected',
  not_possible: 'Last question not possible',
};

const WORKING = new Set(['pending', 'running', 'awaiting_approval']);

/**
 * Left column: new analysis, the dashboards by name, the analyses (each opens with its runs)
 * and the data sources (databases and uploaded files). Picking a data source chooses the
 * dataset of the next analysis.
 */
export default function Sidebar({
  analyses, activeId, health, datasets, dataset, onPickDataset, open, onClose, onSelect, onNew, onDelete,
  uploading, onUpload, dashboards, activeDashboard, onOpenDashboard,
}) {
  const [confirmId, setConfirmId] = useState(null); // the analysis whose "Delete?" question is open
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
        err.status === 401 ? 'Deleting needs the access code. Start an analysis first and unlock.' : err.message,
      );
    } finally {
      setDeleting(false);
    }
  };

  const groups = [];
  for (const analysis of analyses) {
    const day = relativeDay(analysis.updated_at);
    if (groups.at(-1)?.day !== day) groups.push({ day, items: [] });
    groups.at(-1).items.push(analysis);
  }
  const datasetName = Object.fromEntries(datasets.map((d) => [d.id, d.name]));
  const nameOf = (id) => datasetName[id] ?? (isFileDataset(id) ? 'Removed file' : id);

  return (
    <aside className={`side ${open ? 'is-open' : ''}`} aria-label="Analyses">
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
          New analysis
        </button>
      </div>

      <nav className="side-list">
        {dashboards.length > 0 && (
          <div className="side-dashboards">
            <div className="label side-day">Dashboards</div>
            {dashboards.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`hist hist-dashboard ${item.id === activeDashboard ? 'is-active' : ''}`}
                onClick={() => onOpenDashboard(item.id)}
                aria-current={item.id === activeDashboard ? 'page' : undefined}
              >
                <span className="mini-tile" aria-hidden="true">
                  <ChartIcon size={14} />
                </span>
                <span className="source-name">
                  <span className="hist-q">{item.title}</span>
                  <span className="hist-ds">{item.latest_day ? `Daily · ${shortDay(item.latest_day)}` : 'Daily'}</span>
                </span>
              </button>
            ))}
            <div className="side-section">Analyses</div>
          </div>
        )}
        {analyses.length === 0 && <p className="side-empty">Your analyses appear here.</p>}
        {groups.map((group) => (
          <div key={group.day}>
            <div className="label side-day">{group.day}</div>
            {group.items.map((item) => (
              <div key={item.id} className="hist-row">
                <button
                  type="button"
                  className={`hist ${item.id === activeId ? 'is-active' : ''}`}
                  onClick={() => onSelect(item.id)}
                  aria-current={item.id === activeId ? 'true' : undefined}
                  title={item.brief}
                >
                  <span className="hist-q">{item.title}</span>
                  <span className="hist-meta">
                    {item.not_possible ? (
                      <StatusPill status="skipped" label="Not possible" />
                    ) : (
                      <StatusPill status={item.status} label={historyLabel(item.status)} />
                    )}
                    {datasets.length > 1 && <span className="hist-ds">{nameOf(item.dataset)}</span>}
                  </span>
                  {item.dashboard && <span className="hist-ds">From a dashboard</span>}
                  {item.last_problem && <span className="hist-ds">{LAST_PROBLEM[item.last_problem]}</span>}
                </button>
                {confirmId === item.id ? (
                  <div className="hist-confirm" role="group" aria-label="Delete this analysis?">
                    <span>Delete this analysis?</span>
                    <button
                      type="button"
                      className="btn btn-small btn-danger"
                      disabled={deleting}
                      onClick={() => confirmDelete(item.id)}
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
                  !WORKING.has(item.status) && (
                    <button
                      type="button"
                      className="icon-btn hist-del"
                      onClick={() => askDelete(item.id)}
                      aria-label="Delete analysis"
                      title="Delete analysis"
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
                  {item.kind === 'file' ? <SheetIcon size={14} /> : <DatabaseIcon size={14} />}
                </span>
                <span className="source-name">
                  {item.name}
                  {item.kind === 'file' ? (
                    <FileState profile={item.profile} />
                  ) : (
                    <SourceState check={health?.checks?.[`dataset_${item.id}`]} checked={Boolean(health)} />
                  )}
                </span>
                {selected && <CheckIcon size={16} className="source-check" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
        <div className="source source-upload">
          <span className="mini-tile is-muted" aria-hidden="true">
            <UploadIcon size={14} />
          </span>
          <span className="source-name">
            {uploading ? 'Uploading…' : 'Upload Excel / CSV'}
            <span className="source-state">{uploading ?? '.xlsx or .csv, up to 10 MB'}</span>
          </span>
          <input
            type="file"
            className="file-input"
            accept={UPLOAD_ACCEPT}
            aria-label="Upload an Excel or CSV file"
            disabled={Boolean(uploading)}
            onChange={(event) => {
              const [file] = event.target.files;
              event.target.value = '';
              if (file) onUpload(file);
            }}
          />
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

function FileState({ profile }) {
  const rows = (profile?.tables ?? []).reduce((sum, t) => sum + t.rows, 0);
  return <span className="source-state">Uploaded file · {formatNumber(rows)} rows</span>;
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
