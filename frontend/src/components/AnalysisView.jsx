import { useEffect, useRef } from 'react';

import {
  calculationSource, chartEditMark, FINAL_TAB, finalReportMark, mainRun, resultRuns, runLabel, runNote,
} from '../state/chat';
import { useFinalReport } from '../state/useFinalReport';
import { endedWithoutResult, FINAL_RUN_STATUSES, insightReport, isFinished, isUnanswerable, openApproval } from '../state/runState';
import ApprovalCard from './ApprovalCard';
import FinalReport from './FinalReport';
import { localTimes, relativeDay } from './format';
import { AlertIcon, ReplayIcon, StopIcon } from './icons';
import { Notice } from './Notice';
import Report from './Report';
import { RunAgainButton } from './RunButtons';
import SqlDetails from './SqlDetails';
import WorkflowCanvas from './WorkflowCanvas';

/**
 * The middle of the screen for one analysis, from top to bottom: the brief, the
 * workflow canvas, your reviews (plan and SQL) and the result. Everything below the
 * brief is built only from the events of the selected run.
 */
export default function AnalysisView({
  analysis, runId, onPickRun, finalOpen, onCombine, state, workflow, stream, replaying, dataset, onReplay,
  onStopReplay, onFollowUp, messages, onOpenChat,
  onStop, onRunAgain,
}) {
  const open = openApproval(state);
  const finished = isFinished(state);

  // Bring what needs you, and then the result, into view as they arrive. A run that had
  // already ended when it was opened is replayed by the stream too: it does not scroll.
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
  return (
    <div className="main-scroll">
      <div className="main-col">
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

        <section className="brief" aria-label="Brief">
          <div className="label">Brief</div>
          <p className="brief-text">{analysis?.brief ?? state.question}</p>
          <p className="muted small">
            {[dataset?.name, analysis?.created_at && relativeDay(analysis.created_at)].filter(Boolean).join(' · ')}
          </p>
        </section>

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
            editable={!replaying}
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
          <WorkflowCanvas key={runId} state={state} workflow={workflow} replaying={replaying} onStop={() => onStop(runId)} />
        )}

        {!showFinal && state.approvals.length > 0 && (
          <section className="stack" aria-label="Your reviews">
            {state.approvals.map((approval) =>
              approval === open ? (
                <div key={approval.seq} ref={approvalRef}>
                  <ApprovalCard runId={runId} approval={approval} replaying={replaying} />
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
          <div ref={resultRef}>
            <Result
              state={state}
              dataset={dataset}
              replaying={replaying}
              chartRevision={chartEditMark(messages, state.runId)}
              onReplay={onReplay}
              onRunAgain={onRunAgain && (() => onRunAgain(runId))}
              onFollowUp={onFollowUp}
            />
          </div>
        )}
      </div>
    </div>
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
function Result({ state, dataset, replaying, chartRevision, onReplay, onRunAgain, onFollowUp }) {
  const report = insightReport(state);
  const replayButton = !replaying && (
    <button type="button" className="btn" onClick={onReplay}>
      <ReplayIcon size={16} />
      Replay run
    </button>
  );

  if (!report) {
    const message = {
      rejected: 'You rejected it, so there is no answer. Run it again, or start a new analysis with more detail.',
      cancelled: 'You stopped this run, so there is no answer.',
    }[state.status] ?? (state.result?.error || 'The run ended without an answer.');
    // The data cannot answer it (e.g. masked names): an answer from the analyst, not an error.
    const notPossible = isUnanswerable(state);
    const tone = notPossible ? 'is-wait' : state.status === 'cancelled' ? '' : 'is-bad';
    const canRunAgain = onRunAgain && !replaying && !notPossible && endedWithoutResult(state.status);
    return (
      <section className="card result-empty" aria-label="Result">
        {notPossible && <div className="label">Not possible with this data</div>}
        <div className="row-gap">
          <span className={`avatar ${tone}`} aria-hidden="true">
            {state.status === 'cancelled' ? <StopIcon size={15} /> : <AlertIcon size={17} />}
          </span>
          <p className="answer-lead">{localTimes(message)}</p>
        </div>
        <div className="actions">
          {canRunAgain && <RunAgainButton key={state.runId} onRunAgain={onRunAgain} className="btn btn-primary" />}
          {replayButton}
        </div>
      </section>
    );
  }

  return (
    <section className="card stack-lg" aria-label="Result">
      <Report state={state} dataset={dataset} editable={!replaying} chartRevision={chartRevision}>
        <details className="disclosure">
          <summary>Queries (SQL)</summary>
          <SqlDetails state={state} />
        </details>
      </Report>
      {report.follow_up_questions?.length > 0 && !replaying && (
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
      <div className="actions">{replayButton}</div>
    </section>
  );
}
