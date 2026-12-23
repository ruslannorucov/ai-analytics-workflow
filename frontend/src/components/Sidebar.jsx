import { useState } from 'react';

import { NEW_DASHBOARD, shortList, usedOn } from '../state/dashboard';
import { useCanWork } from '../state/session';
import { UPLOAD_ACCEPT } from '../state/uploads';
import { useStoredFlag } from '../state/useStoredFlag';
import { isFileDataset } from '../state/workflow';
import { formatNumber, relativeDay, statusInfo } from './format';
import { CheckIcon, ChevronIcon, CloseIcon, DatabaseIcon, LogoIcon, PlusIcon, SheetIcon, TrashIcon, UploadIcon } from './icons';
import StatusPill from './StatusPill';

// How the newest calculation ended, when the analysis is shown by an earlier result.
const LAST_PROBLEM = {
  failed: 'Last calculation failed',
  cancelled: 'Last calculation stopped',
  rejected: 'Last calculation rejected',
  not_possible: 'Last question not possible',
};

const WORKING = new Set(['pending', 'running', 'awaiting_approval']);
const SHOWN_DASHBOARDS = 5; // longer lists end with "Show all"
const SHOWN_ANALYSES = 8;

/**
 * Left column, three sections: the dashboards, the analyses (each opens with its runs) and,
 * folded at the bottom, the data sources (databases and uploaded files). Picking a data
 * source chooses the dataset of the next analysis; the folded line names it. A viewer has the
 * two lists, without the ways to add and delete.
 */
export default function Sidebar({
  analyses, activeId, health, datasets, dataset, onPickDataset, open, onClose, onSelect, onNew, onDelete, onUsedOn,
  uploading, onUpload, dashboards, activeDashboard, onOpenDashboard, onDeleteDashboard,
}) {
  const canWork = useCanWork();
  const [allDashboards, setAllDashboards] = useState(false);
  const [allAnalyses, setAllAnalyses] = useState(false);

  const shownDashboards = shortList(dashboards, SHOWN_DASHBOARDS, activeDashboard, allDashboards);
  const shownAnalyses = shortList(analyses, SHOWN_ANALYSES, activeId, allAnalyses);
  const groups = [];
  for (const analysis of shownAnalyses) {
    const day = relativeDay(analysis.updated_at);
    if (groups.at(-1)?.day !== day) groups.push({ day, items: [] });
    groups.at(-1).items.push(analysis);
  }
  const datasetName = Object.fromEntries(datasets.map((d) => [d.id, d.name]));
  const nameOf = (id) => datasetName[id] ?? (isFileDataset(id) ? 'Removed file' : id);

  return (
    <aside className={`side ${open ? 'is-open' : ''}`} aria-label="Dashboards and analyses">
      <div className="side-top">
        <div className="logo" aria-hidden="true">
          <LogoIcon size={19} />
        </div>
        <div className="side-title">AI Analytics</div>
        <button type="button" className="icon-btn only-drawer" onClick={onClose} aria-label="Close menu">
          <CloseIcon />
        </button>
      </div>

      <nav className="side-list">
        <section aria-labelledby="side-dashboards">
          <SectionHead id="side-dashboards" title="Dashboards" what="dashboard"
            onNew={canWork ? () => onOpenDashboard(NEW_DASHBOARD) : null} />
          {dashboards.length === 0 && <p className="side-empty">{canWork ? 'Put results of your analyses side by side.' : 'No dashboards yet.'}</p>}
          {shownDashboards.map((item) => (
            <Row key={item.id} active={item.id === activeDashboard} what="dashboard"
              onOpen={() => onOpenDashboard(item.id)} onDelete={canWork ? () => onDeleteDashboard(item.id) : null}>
              <span className="hist-q">{item.title}</span>
              <span className="hist-ds">
                {item.card_count === 0 ? 'Empty' : `${item.card_count} ${item.card_count === 1 ? 'result' : 'results'}`}
              </span>
            </Row>
          ))}
          <ShowAll all={allDashboards} shown={shownDashboards.length} total={dashboards.length}
            onToggle={() => setAllDashboards((v) => !v)} />
        </section>

        <section className="side-analyses" aria-labelledby="side-analyses">
          <SectionHead id="side-analyses" title="Analyses" what="analysis" onNew={canWork ? onNew : null} />
          {analyses.length === 0 && <p className="side-empty">{canWork ? 'Your analyses appear here.' : 'No analyses yet.'}</p>}
          {groups.map((group) => (
            <div key={group.day}>
              <div className="side-day">{group.day}</div>
              {group.items.map((item) => (
                <Row key={item.id} active={item.id === activeId} what="analysis" hint={item.brief}
                  onOpen={() => onSelect(item.id)} onDelete={!canWork || WORKING.has(item.status) ? null : () => onDelete(item.id)}
                  warning={async () => usedOn(await onUsedOn(item.id))}>
                  <span className="hist-q">{item.title}</span>
                  <span className="hist-meta">
                    {item.not_possible ? (
                      <StatusPill status="skipped" label="Not possible" />
                    ) : (
                      <StatusPill status={item.status} label={historyLabel(item.status)} />
                    )}
                    {datasets.length > 1 && <span className="hist-ds">{nameOf(item.dataset)}</span>}
                  </span>
                  {item.last_problem && <span className="hist-ds">{LAST_PROBLEM[item.last_problem]}</span>}
                </Row>
              ))}
            </div>
          ))}
          <ShowAll all={allAnalyses} shown={shownAnalyses.length} total={analyses.length}
            onToggle={() => setAllAnalyses((v) => !v)} />
        </section>
      </nav>

      {canWork && (
        <DataSources datasets={datasets} dataset={dataset} health={health} onPick={onPickDataset}
          uploading={uploading} onUpload={onUpload} />
      )}
    </aside>
  );
}

function SectionHead({ id, title, what, onNew }) {
  return (
    <div className="side-head">
      <h2 className="label" id={id}>{title}</h2>
      {onNew && (
        <button type="button" className="link-btn side-new" onClick={onNew} aria-label={`New ${what}`}>
          <PlusIcon size={15} /> New
        </button>
      )}
    </div>
  );
}

function ShowAll({ all, shown, total, onToggle }) {
  if (!all && shown === total) return null;
  return (
    <button type="button" className="link-btn side-all" onClick={onToggle}>
      {all ? 'Show less' : `Show all (${total})`}
    </button>
  );
}

/**
 * One dashboard or analysis: opens on a click; its delete button asks first (onDelete null: not now).
 * warning(): a promise of what to know before deleting it ('' for nothing).
 */
function Row({ active, what, hint, onOpen, onDelete, warning, children }) {
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState(''); // the warning; null while it is looked up
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState(null);

  const ask = async () => {
    setAsking(true);
    if (!warning) return;
    setNote(null);
    setNote(await warning().catch(() => '')); // deleting works without it
  };
  const confirm = async () => {
    setDeleting(true);
    setError(null);
    try {
      await onDelete(); // the row leaves with the list
    } catch (err) {
      setError(err.message);
      setDeleting(false);
    }
  };

  return (
    <div className="hist-row">
      <button type="button" className={`hist ${active ? 'is-active' : ''}`} onClick={onOpen}
        aria-current={active ? 'page' : undefined} title={hint}>
        {children}
      </button>
      {asking ? (
        <div className="hist-confirm" role="group" aria-label={`Delete this ${what}?`}>
          <span>Delete this {what}?</span>
          {note && <p className="hist-note" role="status">{note}</p>}
          <button type="button" className="btn btn-small btn-danger" disabled={deleting || note === null} onClick={confirm}>
            Delete
          </button>
          <button type="button" className="btn btn-small" disabled={deleting}
            onClick={() => {
              setAsking(false);
              setError(null);
            }}>
            Cancel
          </button>
          {error && <p className="hist-error" role="alert">{error}</p>}
        </div>
      ) : (
        onDelete && (
          <button type="button" className="icon-btn hist-del" onClick={ask}
            aria-label={`Delete ${what}`} title={`Delete ${what}`}>
            <TrashIcon size={16} />
          </button>
        )
      )}
    </div>
  );
}

/** Folded by default, so more sources do not make the column longer; the choice is remembered. */
function DataSources({ datasets, dataset, health, onPick, uploading, onUpload }) {
  const [open, toggle] = useStoredFlag('dataSourcesOpen');
  return (
    <div className="side-sources">
      <div className="source-head">
        <button type="button" className="source-toggle" onClick={toggle} aria-expanded={open} aria-controls="source-panel">
          <span className="source-name">
            <span className="label" id="sources-label">Data sources ({datasets.length})</span>
            {!open && dataset && (
              <span className="source-current" title="The next analysis uses this data source">
                {uploading ?? `Using ${dataset.name}`}
              </span>
            )}
            {!open && dataset && dataset.kind !== 'file' && health && health.checks?.[`dataset_${dataset.id}`]?.status !== 'ok' && (
              <SourceState check={null} checked />
            )}
          </span>
          <ChevronIcon size={16} className={`source-chevron ${open ? 'is-open' : ''}`} />
        </button>
        {!open && (
          <span className="icon-btn icon-btn-small source-upload-small" title="Upload Excel / CSV">
            <UploadIcon size={16} />
            <FileInput uploading={uploading} onUpload={onUpload} />
          </span>
        )}
      </div>
      {open && (
        <div id="source-panel" className="source-panel">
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
                  onClick={() => onPick(item.id)}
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
            <FileInput uploading={uploading} onUpload={onUpload} />
          </div>
        </div>
      )}
    </div>
  );
}

/** Invisible over its parent, so the whole parent opens the file dialog. */
function FileInput({ uploading, onUpload }) {
  return (
    <input
      type="file"
      className="file-input"
      accept={UPLOAD_ACCEPT}
      aria-label="Upload an Excel or CSV file"
      disabled={Boolean(uploading)}
      onChange={(event) => {
        const [file] = event.target.files;
        event.target.value = ''; // the same file can be chosen again after an error
        if (file) onUpload(file);
      }}
    />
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
