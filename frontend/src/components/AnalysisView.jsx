import { useEffect, useRef, useState } from 'react';

import {
  calculationSource, chartEditMark, continueNode, FINAL_TAB, finalReportMark, mainRun, resultRuns, runLabel, runNote,
} from '../state/chat';
import { useCanWork } from '../state/session';
import { useFinalReport } from '../state/useFinalReport';
import { endedWithoutResult, FINAL_RUN_STATUSES, insightReport, isFinished, isUnanswerable, openApproval } from '../state/runState';
import ApprovalCard from './ApprovalCard';
import FinalReport from './FinalReport';
import { formatDay, localTimes, relativeDay } from './format';
import { AlertIcon, EditIcon, PlusIcon, StopIcon } from './icons';
import { Notice } from './Notice';
import Report from './Report';
import { RepeatRunButtons } from './RunButtons';
import SqlDetails from './SqlDetails';
import WorkflowCanvas from './WorkflowCanvas';

/**
 * The middle of the screen for one analysis, from top to bottom: the brief, the
 * workflow canvas, your reviews (plan and SQL) and the result. Everything below the
 * brief is built only from the events of the selected run. target: the dashboard the
 * analysis was started for; a finished result is offered to it.
 */
export default function AnalysisView({
  analysis, runId, onPickRun, finalOpen, onCombine, state, workflow, stream, dataset, onFollowUp, messages,
  onOpenChat, onStop, onRunAgain, onChangeBrief, target, onAddToTarget, onOpenDashboard,
}) {
  const open = openApproval(state);
  const finished = isFinished(state);

  // Bring what needs you, and then the result, into view as they arrive. A run that had
  // already ended when it was opened also arrives as events: it does not scroll.
  const approvalRef = useRef(null);
  const resultRef = useRef(null);
  const endedBeforeOpen = FINAL_RUN_STATUSES.has(stream.run?.status);
  useEffect(() => {
    if (open && !endedBeforeOpen) approvalRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [open?.seq]);
  useEffect(() => {
    if (finished && stream.run && !endedBeforeOpen) resultRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }, [finished]);

  const runs = analysis?.runs ?? [];
  const shown = runs.find((run) => run.id === runId);
  const results = resultRuns(runs, messages);
  const { final } = useFinalReport(analysis?.id, finalReportMark(messages), results.map((r) => r.id).join());
  const showFinal = finalOpen && final;
  // The button: combine when there are two results and no final report, or newer results than it has.
  const combineLabel = final ? (final.new_results.length > 0 ? 'Update final report' : null) : 'Combine results';
  const canCombine = onCombine && results.length >= 2 && combineLabel;
  const runAgain = onRunAgain && ((options) => onRunAgain(runId, options));
  return (
    <div className="main-scroll">
      <div className="main-col">
        {stream.error && <Notice tone="bad">{stream.error}</Notice>}
        {stream.connection === 'reconnecting' && <Notice tone="wait">Connection lost. Reconnecting…</Notice>}

        <Brief
          key={`brief-${analysis?.id}`} // an analysis can have the id of its first run, the key of the canvas
          brief={analysis?.brief ?? state.question}
          answered={shown?.trigger === 'initial' && !showFinal ? shown.question : null}
          meta={[
            dataset?.name,
            analysis?.created_at && relativeDay(analysis.created_at),
            // Started from the chat of the fixed daily dashboard, which the app had until December 2026.
            analysis?.dashboard_day && `From the daily dashboard of ${formatDay(analysis.dashboard_day)}`,
          ].filter(Boolean).join(' · ')}
          onChange={onChangeBrief}
        />

        {runs.length > 1 && (
          <div className="result-tabs-bar">
            <div className="result-tabs" role="tablist" aria-label="Questions of this analysis">
              {runs.map((run) => (
                <button
                  type="button"
                  role="tab"
                  key={run.id}
                  className={`result-tab ${run.id === runId && !showFinal ? 'is-on' : ''}`}
                  aria-selected={run.id === runId && !showFinal}
                  onClick={() => onPickRun(run.id)}
                  title={run.question}
                >
                  <span className="result-tab-num">{run.seq}</span>
                  <span className="result-tab-text">{runLabel(run, messages)}</span>
                  {runNote(run, messages) && <span className="result-tab-note">{runNote(run, messages)}</span>}
                </button>
              ))}
              {final && (
                <button
                  type="button"
                  role="tab"
                  className={`result-tab result-tab-final ${showFinal ? 'is-on' : ''}`}
                  aria-selected={Boolean(showFinal)}
                  onClick={() => onPickRun(FINAL_TAB)}
                  title="All results in one report"
                >
                  Final report
                </button>
              )}
            </div>
            {canCombine && (
              <button type="button" className="btn btn-small" onClick={onCombine}
                title="The Report Agent puts every result into one final report">
                {combineLabel}
              </button>
            )}
          </div>
        )}

        {showFinal && (
          <FinalReport
            final={final}
            analysis={analysis}
            dataset={dataset}
            messages={messages}
            chartRevisions={(id) => chartEditMark(messages, id)}
            onOpenRun={onPickRun}
            onCombine={canCombine ? onCombine : null}
          />
        )}

        {!showFinal && shown?.trigger === 'chat' && (
          <FromChat
            run={shown}
            source={calculationSource(messages, shown.id)}
            onBack={() => onPickRun(mainRun(runs).id)}
            onOpenChat={onOpenChat}
          />
        )}

        {!showFinal && (
          <WorkflowCanvas key={runId} state={state} workflow={workflow} onStop={() => onStop(runId)}
            onRunAgain={runAgain} />
        )}

        {!showFinal && state.approvals.length > 0 && (
          <section className="stack" aria-label="Your reviews">
            {state.approvals.map((approval) =>
              approval === open ? (
                <div key={approval.seq} ref={approvalRef}>
                  <ApprovalCard runId={runId} approval={approval} />
                </div>
              ) : (
                approval.decision && (
                  <DecisionBubble key={approval.seq} decision={approval.decision} plan={approval.kind === 'plan_approval'} />
                )
              ),
            )}
          </section>
        )}

        {!showFinal && finished && (
          <div ref={resultRef} className="stack">
            {target && insightReport(state) && (
              <section className="for-dashboard" aria-label="The dashboard of this analysis">
                {analysis.plan_approved ? (
                  <span>This analysis is a part of the dashboard <b>{target.title}</b>. Its main result goes there by itself.</span>
                ) : (
                  <span>You started this analysis for the dashboard <b>{target.title}</b>.</span>
                )}
                <span className="actions">
                  <button type="button" className="btn btn-small btn-primary" onClick={onAddToTarget}>
                    <PlusIcon size={15} /> <span className="cut">{analysis.plan_approved ? 'Add more' : `Add to ${target.title}`}</span>
                  </button>
                  <button type="button" className="btn btn-small" onClick={() => onOpenDashboard(target.id)}>Open dashboard</button>
                </span>
              </section>
            )}
            <Result
              state={state}
              dataset={dataset}
              chartRevision={chartEditMark(messages, state.runId)}
              continueFrom={continueNode(shown, runs, state.result?.continue_from)}
              onRunAgain={runAgain}
              onFollowUp={onFollowUp}
            />
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * What the analysis is about. Changing it plans again in a new run; a run of an earlier
 * brief shows the brief it answered.
 */
function Brief({ brief, answered, meta, onChange }) {
  const [draft, setDraft] = useState(null); // null: not editing
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const earlier = answered != null && answered !== brief;

  const submit = async (event) => {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      await onChange(draft.trim());
      setDraft(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  };

  if (draft !== null) {
    return (
      <form className="brief" aria-label="Edit the brief" onSubmit={submit}>
        <label className="label" htmlFor="edit-brief">Brief</label>
        <textarea id="edit-brief" className="field" rows={4} maxLength={2000} value={draft} autoFocus disabled={sending}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => event.key === 'Escape' && setDraft(null)} />
        <p className="muted small">The Orchestrator makes a new plan from it. Earlier results stay in their tabs.</p>
        <div className="actions">
          <button type="submit" className="btn btn-primary btn-small" disabled={sending || !onChange || draft.trim().length < 3}>
            {sending ? 'Starting…' : 'Plan again'}
          </button>
          <button type="button" className="btn btn-small" disabled={sending} onClick={() => setDraft(null)}>
            Cancel
          </button>
        </div>
        {error && <p className="error-text small" role="alert">{error}</p>}
      </form>
    );
  }
  return (
    <section className="brief" aria-label="Brief">
      <div className="brief-head">
        <span className="label">{earlier ? 'Earlier brief' : 'Brief'}</span>
        {onChange && !earlier && (
          <button type="button" className="icon-btn icon-btn-small" title="Edit the brief and plan again"
            aria-label="Edit the brief" onClick={() => setDraft(brief)}>
            <EditIcon size={15} />
          </button>
        )}
      </div>
      <p className="brief-text">{earlier ? answered : brief}</p>
      <p className="muted small">{earlier ? 'This run answered the brief before you changed it.' : meta}</p>
    </section>
  );
}

/** Above a calculation asked for in the chat: what was asked, and the way back. */
function FromChat({ run, source, onBack, onOpenChat }) {
  return (
    <section className="from-chat" aria-label="Where this calculation comes from">
      <div className="label">Calculation {run.seq} · from the chat</div>
      {source?.question && <p className="from-chat-question">“{source.question}”</p>}
      <p className="muted small">{source?.task ?? run.question}</p>
      <div className="actions">
        <button type="button" className="btn btn-small" onClick={onBack}>
          Back to the main analysis
        </button>
        {onOpenChat && (
          <button type="button" className="btn btn-small" onClick={onOpenChat}>
            Open the chat
          </button>
        )}
      </div>
    </section>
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

/** The end of the run: the full report and the SQL behind it, or why there is no answer. */
function Result({ state, dataset, chartRevision, continueFrom, onRunAgain, onFollowUp }) {
  const canWork = useCanWork();
  const report = insightReport(state);

  if (!report) {
    const message = {
      rejected: 'You rejected it, so there is no answer. Run it again, or start a new analysis with more detail.',
      cancelled: 'You stopped this run, so there is no answer.',
    }[state.status] ?? (state.result?.error || 'The run ended without an answer.');
    // The data cannot answer it (e.g. masked names): an answer from the analyst, not an error.
    const notPossible = isUnanswerable(state);
    const tone = notPossible ? 'is-wait' : state.status === 'cancelled' ? '' : 'is-bad';
    const canRunAgain = onRunAgain && !notPossible && endedWithoutResult(state.status);
    return (
      <section className="card result-empty" aria-label="Result">
        {notPossible && <div className="label">Not possible with this data</div>}
        <div className="row-gap">
          <span className={`avatar ${tone}`} aria-hidden="true">
            {state.status === 'cancelled' ? <StopIcon size={15} /> : <AlertIcon size={17} />}
          </span>
          <p className="answer-lead">{localTimes(message)}</p>
        </div>
        {canRunAgain && (
          <RepeatRunButtons key={state.runId} continueFrom={continueFrom} onRunAgain={onRunAgain} />
        )}
      </section>
    );
  }

  return (
    <section className="card stack-lg" aria-label="Result">
      <Report state={state} dataset={dataset} chartRevision={chartRevision}>
        <details className="disclosure">
          <summary>Queries (SQL)</summary>
          <SqlDetails state={state} />
        </details>
      </Report>
      {canWork && report.follow_up_questions?.length > 0 && (
        <div className="ask-next">
          <div className="muted small">Ask your analyst next</div>
          <div className="chips">
            {report.follow_up_questions.map((text) => (
              <button type="button" key={text} className="chip" onClick={() => onFollowUp(text)}>
                {text}
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
