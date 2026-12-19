import { useState } from 'react';

import { sendApproval } from '../api/client';
import { ReviewIcon } from './icons';

/**
 * The SQL approval request (awaiting_approval) as a chat card.
 *
 * Sending a decision does not change the screen by itself: the card stays until
 * the approval_received event comes back over SSE. So what you see is always
 * what the backend recorded, even if the POST and the stream race.
 */
export default function ApprovalCard({ runId, approval, replaying }) {
  const [feedback, setFeedback] = useState('');
  const [sending, setSending] = useState(null); // 'approve' | 'reject' while the POST runs
  const [error, setError] = useState(null);
  const count = approval.queries.length;

  const decide = async (approved) => {
    setSending(approved ? 'approve' : 'reject');
    setError(null);
    try {
      await sendApproval(runId, approved, feedback.trim());
    } catch (err) {
      setError(err.status === 409 ? 'This run is no longer waiting for a decision.' : err.message);
      setSending(null);
    }
  };

  const disabled = Boolean(sending) || replaying;
  const hasFeedback = feedback.trim().length > 0;

  return (
    <div className="agent-row">
      <div className="avatar is-wait" aria-hidden="true">
        <ReviewIcon size={17} />
      </div>
      <section className="approval" aria-label="SQL review">
        <h2 className="approval-title">
          {approval.attempt > 1
            ? 'I rewrote the SQL with your feedback. Shall I run it?'
            : `I wrote ${count} ${count === 1 ? 'query' : 'queries'}. Please review before I run ${count === 1 ? 'it' : 'them'}.`}
        </h2>
        <p className="muted small">
          Read-only and checked by the SQL guard. Attempt {approval.attempt} of {approval.maxAttempts}.
        </p>
        {approval.approach && <p className="approach">{approval.approach}</p>}

        {approval.queries.map((query, index) => (
          <div key={index} className="query">
            <div className="query-purpose">
              {count > 1 && <span className="query-no">{index + 1}</span>}
              {query.purpose}
            </div>
            <pre className="code">{query.sql}</pre>
          </div>
        ))}

        <label htmlFor={`feedback-${approval.seq}`} className="field-label">
          Feedback <span className="muted">(if you reject, the agent rewrites the SQL with it)</span>
        </label>
        <textarea
          id={`feedback-${approval.seq}`}
          className="field"
          rows={2}
          value={feedback}
          onChange={(event) => setFeedback(event.target.value)}
          placeholder="e.g. Only include categories with at least 100 reviews"
          disabled={disabled}
        />
        <div className="actions">
          <button type="button" className="btn btn-primary" onClick={() => decide(true)} disabled={disabled}>
            {sending === 'approve' ? 'Sending…' : 'Approve and run'}
          </button>
          <button type="button" className="btn" onClick={() => decide(false)} disabled={disabled}>
            {sending === 'reject' ? 'Sending…' : hasFeedback ? 'Reject with feedback' : 'Reject and stop'}
          </button>
        </div>
        {replaying && <p className="muted small">Replay: this decision was already made in the recorded run.</p>}
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
      </section>
    </div>
  );
}
