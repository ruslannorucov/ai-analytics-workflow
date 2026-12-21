import { useEffect, useRef } from 'react';

import { reportPdfUrl } from '../api/client';
import { workflowSteps } from '../state/workflow';
import {
  activeNodeId, capabilityGaps, insightReport, isFinished, nodeStatus, openApproval, qualityReport, reviewStatus,
} from '../state/runState';
import ApprovalCard from './ApprovalCard';
import { formatCost, formatDuration, formatNumber, shortName } from './format';
import { AlertIcon, ChartIcon, DownloadIcon, ReplayIcon, SparkIcon, nodeIcon } from './icons';

/** The middle column: one run told as a conversation, built only from the run's events. */
export default function Conversation({
  runId, state, workflow, stream, replaying, loadError, dataset, onShowPanel, onReplay, onStopReplay, onSuggest,
}) {
  const end = useRef(null);
  const count = state.lastSeq;
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' });
  }, [count, runId]);

  const suggest = (text) => {
    onSuggest(text);
    document.getElementById('question')?.focus();
  };

  if (!runId) return <Welcome dataset={dataset} onSuggest={suggest} error={loadError} />;

  const open = openApproval(state);
  const finished = isFinished(state);

  return (
    <div className="chat-scroll">
      <div className="chat-col">
        {replaying && (
          <div className="replay-bar" role="status">
            <ReplayIcon size={16} />
            <span>Replaying the recorded events of this run</span>
            <button type="button" className="link-btn" onClick={onStopReplay}>
              Skip to the end
            </button>
          </div>
        )}
        {stream.error && <Notice tone="bad">{stream.error}</Notice>}
        {stream.connection === 'reconnecting' && <Notice tone="wait">Connection lost. Reconnecting…</Notice>}

        {state.question && <div className="bubble-user">{state.question}</div>}

        <StatusCard state={state} workflow={workflow} onShowPanel={onShowPanel} />

        {state.approvals.map((approval) => (
          <div key={approval.seq} className="stack">
            {approval === open ? (
              <ApprovalCard runId={runId} approval={approval} replaying={replaying} />
            ) : (
              approval.decision && <DecisionBubble decision={approval.decision} plan={approval.kind === 'plan_approval'} />
            )}
          </div>
        ))}

        {finished && (
          <FinalMessage state={state} onShowPanel={onShowPanel} onReplay={onReplay} onSuggest={suggest} replaying={replaying} />
        )}
        <div ref={end} />
      </div>
    </div>
  );
}

function Welcome({ dataset, onSuggest, error }) {
  return (
    <div className="chat-scroll">
      <div className="chat-col welcome">
        <div className="welcome-icon" aria-hidden="true">
          <SparkIcon size={26} />
        </div>
        <h2>What do you want to know?</h2>
        <p className="muted">
          Ask a business question in your own words, in any language. Three AI agents plan the analysis, query the
          data and explain the result, and you can watch every step.
        </p>
        {dataset && (
          <p className="welcome-dataset">
            Asking about <strong>{dataset.name}</strong>. {dataset.description}
          </p>
        )}
        {error && <Notice tone="bad">{error}</Notice>}
        <div className="chips">
          {(dataset?.sample_questions ?? []).map((text) => (
            <button type="button" key={text} className="chip" onClick={() => onSuggest(text)}>
              {text}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

/** One line that follows the run: small node icons plus what the active agent does now. */
function StatusCard({ state, workflow, onShowPanel }) {
  const steps = workflowSteps(workflow);
  const active = activeNodeId(state);
  let title;
  let line;
  if (isFinished(state)) {
    title = { completed: 'Analysis complete', needs_review: 'Analysis complete, please check it', failed: 'The run failed', rejected: 'The run stopped', cancelled: 'The run was cancelled' }[state.status];
    const parts = [];
    if (state.result?.duration_ms != null) parts.push(formatDuration(state.result.duration_ms));
    if (state.result?.total_tokens) parts.push(`${formatNumber(state.result.total_tokens)} tokens`);
    if (state.result?.cost_estimate_usd != null) parts.push(`≈ ${formatCost(state.result.cost_estimate_usd)}`);
    line = parts.join(' · ');
  } else if (active) {
    title = shortName(active);
    line = state.nodes[active].status === 'awaiting_approval' ? 'Waiting for your review' : state.nodes[active].activity || 'Working…';
  } else if (state.status === 'pending' && !state.startedAt) {
    title = 'Queued';
    line = 'Waiting for a free worker';
  } else {
    title = 'Working';
    line = 'Moving to the next step';
  }

  return (
    <div className="agent-row">
      <div className="avatar" aria-hidden="true">
        <SparkIcon size={17} />
      </div>
      <div className="status-card">
        <div className="mini-steps" aria-hidden="true">
          {steps.map((step) => {
            const Icon = nodeIcon(step.id);
            const status = step.checkpointOf ? reviewStatus(state, step.checkpointOf) : nodeStatus(state, step.id);
            return (
              <span key={step.id} className={`mini-tile s-${status}`}>
                <Icon size={13} strokeWidth={2.2} />
              </span>
            );
          })}
        </div>
        <div className="status-text" aria-live="polite">
          <b>{title}</b>
          {line && <span className="muted"> · {line}</span>}
        </div>
        <button type="button" className="btn btn-small" onClick={() => onShowPanel('workflow')}>
          Workflow
        </button>
      </div>
    </div>
  );
}

function DecisionBubble({ decision, plan }) {
  const what = plan ? 'the plan' : 'the SQL';
  return (
    <div className="bubble-user">
      {decision.approved ? (
        <b>Approved {what}</b>
      ) : decision.feedback && plan ? (
        <>
          <b>Change the plan:</b> {decision.feedback}
        </>
      ) : (
        <>
          <b>Rejected {what}{decision.feedback ? ':' : ''}</b> {decision.feedback}
        </>
      )}
    </div>
  );
}

function FinalMessage({ state, onShowPanel, onReplay, onSuggest, replaying }) {
  const report = insightReport(state);
  const actions = (
    <div className="actions">
      {report && (
        <button type="button" className="btn btn-primary" onClick={() => onShowPanel('report')}>
          <ChartIcon size={16} />
          Open report
        </button>
      )}
      {report && (
        <a className="btn" href={reportPdfUrl(state.runId)} download>
          <DownloadIcon size={16} />
          Download PDF
        </a>
      )}
      {!replaying && (
        <button type="button" className="btn" onClick={onReplay}>
          <ReplayIcon size={16} />
          Replay run
        </button>
      )}
    </div>
  );

  if (!report) {
    const message =
      state.status === 'rejected'
        ? 'You rejected the SQL, so the run stopped. Ask again with more detail if you want a new attempt.'
        : state.result?.error || 'The run ended without an answer.';
    return (
      <div className="agent-row">
        <div className="avatar is-bad" aria-hidden="true">
          <AlertIcon size={17} />
        </div>
        <div className="answer">
          <p className="answer-lead">{message}</p>
          {actions}
        </div>
      </div>
    );
  }

  const findings = report.verified_findings.slice(0, 2);
  const hypothesis = report.hypotheses[0];
  const gaps = capabilityGaps(state);
  const quality = qualityReport(state);
  const qualityProblems = quality ? quality.checks.filter((c) => c.status === 'fail' || c.status === 'warning') : [];
  return (
    <div className="agent-row">
      <div className="avatar" aria-hidden="true">
        <SparkIcon size={17} />
      </div>
      <div className="answer">
        {state.status === 'needs_review' && (
          <Notice tone="wait">Please check this answer before you use it. {state.nodes.insight?.error}</Notice>
        )}
        {gaps.length > 0 && (
          <Notice tone="muted">
            Not possible yet: {gaps.map((gap) => gap.request).join('; ')}. I answered the rest.
          </Notice>
        )}
        <p className="answer-lead">{report.headline}</p>
        <ul className="answer-points">
          {findings.map((finding) => (
            <li key={finding.statement}>{finding.statement}</li>
          ))}
          {hypothesis && (
            <li>
              <span className="hyp-word">Hypothesis:</span> {hypothesis.statement}
            </li>
          )}
        </ul>
        {qualityProblems.length > 0 && (
          <p className="small muted">
            Data quality: {qualityProblems.length} {qualityProblems.length === 1 ? 'problem' : 'problems'} found in the
            data behind this answer.{' '}
            <button type="button" className="link-btn" onClick={() => onShowPanel('report')}>
              See the report
            </button>
          </p>
        )}
        {actions}
        {report.follow_up_questions?.length > 0 && !replaying && (
          <div className="ask-next">
            <div className="muted small">Ask next</div>
            <div className="chips">
              {report.follow_up_questions.map((text) => (
                <button type="button" key={text} className="chip" onClick={() => onSuggest(text)}>
                  {text}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function Notice({ tone, children }) {
  return (
    <div className={`notice tone-${tone}`} role={tone === 'bad' ? 'alert' : 'status'}>
      {children}
    </div>
  );
}
