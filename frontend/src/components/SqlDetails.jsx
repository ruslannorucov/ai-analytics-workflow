import { useState } from 'react';

import { analysisResult, sqlApprovals } from '../state/runState';
import { formatNumber } from './format';
import StatusPill from './StatusPill';

/** The SQL behind a result: what the SQL guard checked, every attempt and the SQL that really ran. */
export default function SqlDetails({ state }) {
  const approvals = sqlApprovals(state);
  const analysis = analysisResult(state);
  const [picked, setPicked] = useState(null);
  const current = approvals.find((a) => a.seq === picked) ?? approvals.at(-1);

  if (!current && !analysis) {
    return <p className="muted">The SQL Agent has not written SQL yet.</p>;
  }

  const tables = [...new Set(approvals.flatMap((a) => a.queries.flatMap((q) => q.tables ?? [])))];
  const rowLimit = current?.queries[0]?.row_limit;

  return (
    <div className="stack-lg">
      <div className="pills-wrap" aria-label="SQL guard checks">
        <StatusPill status="completed" label="SELECT only" />
        <StatusPill status="completed" label="Read-only role" />
        {tables.length > 0 && <StatusPill status="completed" label={`${tables.length} approved views`} />}
        {rowLimit && <StatusPill status="completed" label={`Row limit ${formatNumber(rowLimit)}`} />}
      </div>

      {approvals.length > 0 && (
        <div className="stack">
          <div className="label">Attempts</div>
          {approvals.map((a) => (
            <button
              type="button"
              key={a.seq}
              className={`attempt ${a === current ? 'is-on' : ''}`}
              onClick={() => setPicked(a.seq)}
              aria-pressed={a === current}
            >
              <StatusPill {...attemptStatus(a)} />
              <span>
                Attempt {a.attempt} · {a.queries.length} {a.queries.length === 1 ? 'query' : 'queries'}
              </span>
            </button>
          ))}
          {current?.decision?.feedback && (
            <p className="small">
              <span className="muted">Your feedback:</span> {current.decision.feedback}
            </p>
          )}
        </div>
      )}

      {analysis && current === approvals.at(-1) ? (
        <div className="stack">
          <div className="label">SQL that ran</div>
          {analysis.queries.map((query, index) => (
            <div key={index} className="query">
              <div className="query-purpose">{query.purpose}</div>
              <pre className="code">{query.sql}</pre>
              <p className="small muted">
                {formatNumber(query.row_count)} rows · {query.duration_ms} ms{query.hit_row_limit ? ' · cut at the row limit' : ''}
              </p>
            </div>
          ))}
          {analysis.notes.length > 0 && (
            <ul className="value-list small">
              {analysis.notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        current && (
          <div className="stack">
            <div className="label">SQL of attempt {current.attempt}</div>
            {current.queries.map((query, index) => (
              <div key={index} className="query">
                <div className="query-purpose">{query.purpose}</div>
                <pre className="code">{query.sql}</pre>
              </div>
            ))}
          </div>
        )
      )}
    </div>
  );
}

function attemptStatus(approval) {
  if (!approval.decision) return { status: 'awaiting_approval', label: 'In review' };
  return approval.decision.approved ? { status: 'completed', label: 'Approved' } : { status: 'rejected', label: 'Rejected' };
}
