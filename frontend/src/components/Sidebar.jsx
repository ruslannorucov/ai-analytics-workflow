import { relativeDay, statusInfo } from './format';
import { CloseIcon, DatabaseIcon, LogoIcon, PlusIcon } from './icons';
import StatusPill from './StatusPill';

/** Left column: new question, the run history (each opens and replays a past run) and the data sources. */
export default function Sidebar({ runs, activeRunId, health, open, onClose, onSelect, onNew }) {
  const groups = [];
  for (const run of runs) {
    const day = relativeDay(run.created_at);
    if (groups.at(-1)?.day !== day) groups.push({ day, runs: [] });
    groups.at(-1).runs.push(run);
  }
  const analytics = health?.checks?.analytics_database;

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
              <button
                type="button"
                key={run.id}
                className={`hist ${run.id === activeRunId ? 'is-active' : ''}`}
                onClick={() => onSelect(run.id)}
                aria-current={run.id === activeRunId ? 'true' : undefined}
                title={run.question}
              >
                <span className="hist-q">{run.question}</span>
                <StatusPill status={run.status} label={historyLabel(run.status)} />
              </button>
            ))}
          </div>
        ))}
      </nav>

      <div className="side-sources">
        <div className="label">Data sources</div>
        <div className="source">
          <span className="mini-tile" aria-hidden="true">
            <DatabaseIcon size={14} />
          </span>
          <span className="source-name">
            Olist e-commerce
            <SourceState check={analytics} checked={Boolean(health)} />
          </span>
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
