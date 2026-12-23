import { useState } from 'react';

import { sendApproval } from '../api/client';
import { useCanWork } from '../state/session';
import { ReviewIcon } from './icons';
import QueryBlock from './QueryBlock';

const AGENT_NAMES = { sql_analysis: 'SQL Agent', insight: 'Insight Agent' };

/**
 * An approval request (awaiting_approval) as a chat card: the plan of a new
 * analysis, or the SQL before it runs.
 *
 * Sending a decision does not change the screen by itself: the card stays until
 * the approval_received event comes back over SSE. So what you see is always
 * what the backend recorded, even if the POST and the stream race. A viewer reads it without
 * the buttons.
 */
export default function ApprovalCard({ runId, approval }) {
  const canWork = useCanWork();
  const [feedback, setFeedback] = useState('');
  const [sending, setSending] = useState(null); // 'approve' | 'reject' while the POST runs
  const [error, setError] = useState(null);
  const count = approval.queries.length;
  const isPlan = approval.kind === 'plan_approval';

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

  const disabled = Boolean(sending);
  const hasFeedback = feedback.trim().length > 0;

  return (
    <div className="agent-row">
      <div className="avatar is-wait" aria-hidden="true">
        <ReviewIcon size={17} />
      </div>
      <section className="approval" aria-label={isPlan ? 'Plan review' : 'SQL review'}>
        {isPlan ? (
          <PlanBody approval={approval} />
        ) : (
          <>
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
              <QueryBlock key={index} number={count > 1 ? index + 1 : null} purpose={query.purpose} sql={query.sql} />
            ))}
          </>
        )}

        {!canWork && <p className="muted small">A member or an owner answers this.</p>}
        {canWork && (
          <>
            <label htmlFor={`feedback-${approval.seq}`} className="field-label">
              {isPlan ? 'Changes' : 'Feedback'}{' '}
              <span className="muted">
                {isPlan ? '(the Orchestrator plans again with them)' : '(if you reject, the agent rewrites the SQL with it)'}
              </span>
            </label>
            <textarea
              id={`feedback-${approval.seq}`}
              className="field"
              rows={2}
              value={feedback}
              onChange={(event) => setFeedback(event.target.value)}
              placeholder={isPlan ? 'e.g. Compare with the same month last year too' : 'e.g. Only include categories with at least 100 reviews'}
              disabled={disabled}
            />
            <div className="actions">
              <button type="button" className="btn btn-primary" onClick={() => decide(true)} disabled={disabled}>
                {sending === 'approve' ? 'Sending…' : isPlan ? 'Start analysis' : 'Approve and run'}
              </button>
              <button type="button" className="btn" onClick={() => decide(false)} disabled={disabled}>
                {sending === 'reject'
                  ? 'Sending…'
                  : hasFeedback
                    ? isPlan ? 'Change the plan' : 'Reject with feedback'
                    : 'Reject and stop'}
              </button>
            </div>
          </>
        )}
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
      </section>
    </div>
  );
}

/** The plan the Orchestrator wants to follow: what it will answer, how, and with which data. */
function PlanBody({ approval }) {
  const plan = approval.plan ?? { steps: [] };
  return (
    <>
      <h2 className="approval-title">
        {approval.attempt > 1 ? 'I changed the plan. Shall I start?' : 'Here is my plan. Shall I start?'}
      </h2>
      <p className="muted small">
        No data is read before you approve. Attempt {approval.attempt} of {approval.maxAttempts}.
      </p>
      {plan.objective && <p className="approach">{plan.objective}</p>}
      <ol className="plan-steps">
        {plan.steps.map((step) => (
          <li key={step.step_id}>
            <span className="plan-agent">{AGENT_NAMES[step.agent] ?? step.agent}</span> {step.task}
          </li>
        ))}
      </ol>
      {plan.required_views?.length > 0 && (
        <p className="small">
          <span className="muted">Data: </span>
          {plan.required_views.join(', ')}
        </p>
      )}
      {plan.assumptions?.length > 0 && (
        <ul className="value-list small">
          {plan.assumptions.map((a) => (
            <li key={a}>{a}</li>
          ))}
        </ul>
      )}
      {approval.cannotDo.length > 0 && (
        <p className="small">
          <span className="muted">Not possible yet: </span>
          {approval.cannotDo.map((gap) => gap.request).join('; ')}
        </p>
      )}
    </>
  );
}
