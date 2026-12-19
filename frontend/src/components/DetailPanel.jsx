import { CloseIcon } from './icons';
import ReportTab from './ReportTab';
import SqlTab from './SqlTab';
import WorkflowTab from './WorkflowTab';

const TABS = [
  { id: 'workflow', label: 'Workflow' },
  { id: 'sql', label: 'SQL' },
  { id: 'report', label: 'Report' },
];

/** Right column (full screen on a phone): how the answer was made, and the full report. */
export default function DetailPanel({ tab, onTab, onClose, state, workflow, replaying }) {
  return (
    <aside className="panel" aria-label="Run details">
      <div className="panel-head">
        <div className="tabs" role="tablist">
          {TABS.map((t) => (
            <button
              type="button"
              role="tab"
              key={t.id}
              id={`tab-${t.id}`}
              aria-selected={tab === t.id}
              aria-controls="panel-body"
              className={`tab ${tab === t.id ? 'is-on' : ''}`}
              onClick={() => onTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Close panel">
          <CloseIcon />
        </button>
      </div>
      <div className="panel-body" id="panel-body" role="tabpanel" aria-labelledby={`tab-${tab}`}>
        {tab === 'workflow' && <WorkflowTab key={state.runId} state={state} workflow={workflow} replaying={replaying} />}
        {tab === 'sql' && <SqlTab key={state.runId} state={state} />}
        {tab === 'report' && <ReportTab state={state} />}
      </div>
    </aside>
  );
}
