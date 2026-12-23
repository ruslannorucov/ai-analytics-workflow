import { useMemo, useState } from 'react';

import { useRunStream } from '../api/useRunStream';
import { asksForApproval, itemState, progress, wantedItems, yesMeans } from '../state/plan';
import { buildRunState, openApproval } from '../state/runState';
import ApprovalCard from './ApprovalCard';
import BriefForm from './BriefForm';
import { localTimes } from './format';
import { AlertIcon, ChartIcon, CheckIcon, RefreshIcon, ReviewIcon, SparkIcon } from './icons';

const STATE_ICONS = { ok: CheckIcon, wait: ReviewIcon, bad: AlertIcon, run: RefreshIcon };

/**
 * What the Dashboard Agent made of a brief, above the cards.
 *
 *   proposed   the list to choose from: results that exist, and new analyses. Nothing has started.
 *   building   how far each item is. The SQL of a new analysis is approved right here.
 *   done       shown only when something did not work, or needs a look
 *   failed     the agent gave no answer: the brief, to try again
 *
 * plan: from useDashboardPlan. onAnalysis(analysisId, runId): opens the page of an analysis.
 */
export default function PlanPanel({ plan: state, onAnalysis }) {
  const { plan, busy, error } = state;
  const [rewriting, setRewriting] = useState(false);

  if (plan.status === 'failed' || rewriting) {
    return (
      <section className="plan" aria-label="Build from a brief">
        <h2>{rewriting ? 'Change the brief' : 'The dashboard was not planned yet'}</h2>
        <BriefForm initial={plan.brief} busy={busy === 'plan'} error={error ?? (rewriting ? null : localTimes(plan.error))}
          onSubmit={async (brief) => {
            if (await state.propose(brief)) setRewriting(false);
          }}>
          <button type="button" className="btn" disabled={Boolean(busy)} onClick={rewriting ? () => setRewriting(false) : state.discard}>
            Cancel
          </button>
        </BriefForm>
      </section>
    );
  }
  if (plan.status === 'proposed') {
    // key: a new plan starts with everything chosen
    return <Proposal key={plan.brief + plan.items.length} state={state} onRewrite={() => setRewriting(true)} onAnalysis={onAnalysis} />;
  }
  const building = plan.status === 'building';
  return (
    <section className="plan" aria-label="Build from a brief">
      <div className="plan-head">
        <div>
          <h2>{building ? 'Building your dashboard' : 'Something is still missing'}</h2>
          <p className="muted small" role="status">{progress(plan)}</p>
        </div>
        <button type="button" className="btn btn-small" disabled={Boolean(busy)} onClick={state.discard}
          title={building ? 'What is on the dashboard stays. The analysis that runs now is stopped.' : 'What is on the dashboard stays.'}>
          {building ? 'Stop' : 'Close'}
        </button>
      </div>
      <ul className="plan-list">
        {wantedItems(plan).map((item) => <Progress key={item.id} item={item} state={state} onAnalysis={onAnalysis} />)}
      </ul>
      {error && <p className="error-text small" role="alert">{error}</p>}
    </section>
  );
}

/** The list to say yes to. Everything is chosen at first. */
function Proposal({ state, onRewrite, onAnalysis }) {
  const { plan, busy, error } = state;
  const [left, setLeft] = useState([]); // ids of the items the user does not want
  const chosen = plan.items.filter((item) => !left.includes(item.id));
  const toggle = (id) => setLeft((ids) => (ids.includes(id) ? ids.filter((other) => other !== id) : [...ids, id]));
  return (
    <section className="plan" aria-label="Build from a brief">
      <div>
        <h2>{plan.items.length > 0 ? 'Here is my plan. Shall I build it?' : 'Nothing in this brief can be shown'}</h2>
        <p className="muted small plan-brief">“{plan.brief}”</p>
      </div>
      <ul className="plan-list">
        {plan.items.map((item) => (
          <li key={item.id} className="plan-item">
            <input type="checkbox" id={`plan-${item.id}`} checked={!left.includes(item.id)} disabled={Boolean(busy)}
              onChange={() => toggle(item.id)} />
            <div className="plan-text">
              <label htmlFor={`plan-${item.id}`}>{item.title}</label>
              {item.kind === 'new' ? (
                <>
                  <p className="small">{item.brief}</p>
                  <p className="muted small">{item.dataset_name}</p>
                </>
              ) : (
                <p className="muted small">
                  {item.dataset_name} · from{' '}
                  <button type="button" className="link-btn small" onClick={() => onAnalysis(item.analysis_id, item.run_id)}>
                    {item.analysis_title}
                  </button>
                </p>
              )}
            </div>
            <span className={`plan-kind ${item.kind === 'new' ? 'is-new' : ''}`}>
              {item.kind === 'new' ? <SparkIcon size={14} /> : <ChartIcon size={14} />}
              {item.kind === 'new' ? 'New analysis' : 'You have it'}
            </span>
          </li>
        ))}
      </ul>
      {plan.missing.length > 0 && (
        <div className="small">
          <span className="muted">Not possible:</span>
          <ul className="value-list">{plan.missing.map((text) => <li key={text}>{text}</li>)}</ul>
        </div>
      )}
      {plan.older_results && (
        <p className="muted small">I looked at your newest results. Older ones can be added with “Add chart”.</p>
      )}
      {error && <p className="error-text small" role="alert">{error}</p>}
      {chosen.length > 0 && <p className="small">{yesMeans(chosen)}</p>}
      <div className="actions">
        {plan.items.length > 0 && (
          <button type="button" className="btn btn-primary" disabled={Boolean(busy) || chosen.length === 0}
            onClick={() => state.build(chosen.map((item) => item.id))}>
            {busy === 'build' ? 'Starting…' : 'Build dashboard'}
          </button>
        )}
        <button type="button" className="btn" disabled={Boolean(busy)} onClick={onRewrite}>Change the brief</button>
        <button type="button" className="btn" disabled={Boolean(busy)} onClick={state.discard}>Discard</button>
      </div>
    </section>
  );
}

/** One item while the dashboard is built. */
function Progress({ item, state, onAnalysis }) {
  const { text, tone } = itemState(item);
  const Icon = STATE_ICONS[tone];
  return (
    <li className="plan-item is-progress">
      <div className="plan-text">
        <span>{item.title}</span>
        <p className={`small plan-state tone-text-${tone}`}>
          {Icon && <Icon size={15} className={tone === 'run' ? 'is-turning' : undefined} />} {localTimes(text)}
        </p>
      </div>
      <span className="actions">
        {item.status === 'failed' && (
          <button type="button" className="btn btn-small" disabled={Boolean(state.busy)} onClick={() => state.retry(item.id)}>
            Try again
          </button>
        )}
        {item.kind === 'new' && item.analysis_id && (
          <button type="button" className="link-btn small" onClick={() => onAnalysis(item.analysis_id, item.run_id)}>
            Open analysis
          </button>
        )}
      </span>
      {asksForApproval(item) && <SqlApproval key={item.run_id} runId={item.run_id} />}
    </li>
  );
}

/** The SQL of an analysis that waits for a yes: the same card as on its own page. */
function SqlApproval({ runId }) {
  const { run, events, error } = useRunStream(runId);
  const approval = useMemo(() => openApproval(buildRunState(run, events)), [run, events]);
  if (error) return <p className="error-text small" role="alert">{error}</p>;
  if (!approval) return null; // still loading, or just answered
  return (
    <div className="plan-approval">
      <ApprovalCard runId={runId} approval={approval} />
    </div>
  );
}
