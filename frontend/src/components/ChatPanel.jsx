import { useEffect, useRef, useState } from 'react';

import {
  chatItems, continueNode, editableQuestion, FINAL_TAB, retryKind, runLabel, takenOffers, unanswerableRuns, unmatchedNumbers,
} from '../state/chat';
import { FINAL_RUN_STATUSES } from '../state/runState';
import CopyButton from './CopyButton';
import { formatDay, localTimes } from './format';
import { CloseIcon, EditIcon, RobotIcon, SendIcon } from './icons';
import { RepeatRunButtons, RunStatusButton } from './RunButtons';
import StatusPill from './StatusPill';

const NO_RUNS = [];

/**
 * The chat of the open analysis, on the right (full screen on a phone). The analyst
 * answers from the results of the analysis and changes how a report's charts look;
 * new numbers are offered first and become a new calculation of the same analysis,
 * shown in the middle like the first one.
 *
 * A dashboard uses the same panel with its own words (title, subtitle, placeholder, basis:
 * where its numbers are). It has no runs: what it offers is a new analysis (onOpenAnalysis), and
 * under an answer it lists what the answer rests on (onShowSource).
 */
export default function ChatPanel({
  chat, runs = NO_RUNS, shownRunId = null, busy = false, invitation, suggestions, onSend, onUnlock, onAccept, onRetry,
  onResend, onStop, onRunAgain, onShowRun, onNewAnalysis, onOpenAnalysis, onShowSource, onClose,
  title = 'Your analyst', subtitle = 'Answers from the results of this analysis',
  placeholder = 'Ask about this analysis…', basis = 'in the results',
}) {
  const [draft, setDraft] = useState('');
  const [code, setCode] = useState('');
  const [declined, setDeclined] = useState(() => new Set()); // suggestions and offers answered "no"
  const listRef = useRef(null);
  const inputRef = useRef(null);
  const { messages, pending, error, needsCode } = chat;
  const notPossible = unanswerableRuns(messages);
  const taken = takenOffers(messages);
  // While an edited question is on its way, the old one is folded already.
  const edit = pending?.editOf != null && { id: 'pending', details: { edit_of: pending.editOf } };
  const items = chatItems(edit ? [...messages, edit] : messages).filter((item) => item !== edit);
  const editable = editableQuestion(items);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages.length, pending]);
  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  const closeOnEscape = (event) => {
    if (event.key === 'Escape') onClose();
  };

  const canSend = !busy && !pending && draft.trim().length > 0;
  const submit = (event) => {
    event?.preventDefault();
    if (!canSend) return;
    onSend(draft.trim());
    setDraft('');
  };
  const ask = (text) => {
    if (!busy && !pending) onSend(text);
  };

  return (
    <aside className="chat" aria-label={title} onKeyDown={closeOnEscape}>
      <header className="chat-head">
        <span className="chat-avatar" aria-hidden="true">
          <RobotIcon size={20} />
        </span>
        <div className="chat-title">
          <b>{title}</b>
          <span className="muted small">{subtitle}</span>
        </div>
        <button type="button" className="icon-btn" aria-label="Close chat" onClick={onClose}>
          <CloseIcon size={18} />
        </button>
      </header>

      <div className="chat-list" ref={listRef} aria-live="polite">
        {messages.length === 0 && !pending && (
          <div className="chat-empty">
            <p>{invitation}</p>
            {suggestions.length > 0 && (
              <div className="chips">
                {suggestions.map((text) => (
                  <button type="button" key={text} className="chip" disabled={busy} onClick={() => ask(text)}>
                    {text}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        {items.map((item) =>
          item.replaced ? (
            <details key={item.id} className="chat-replaced">
              <summary>Replaced by your edit</summary>
              {item.replaced.map((message) => (
                <p key={message.id} className="chat-text small">
                  <b>{message.role === 'user' ? 'You' : 'Analyst'}:</b> {message.content}
                </p>
              ))}
            </details>
          ) : item.role === 'user' ? (
            <Question key={item.id} text={item.content} editable={item.id === editable?.id && !busy && !pending}
              onEdit={(text) => onSend(text, item.id)} />
          ) : (
            <AnalystMessage
              key={item.id}
              message={item}
              runs={runs}
              notPossible={notPossible}
              shownRunId={shownRunId}
              declined={declined.has(item.id)}
              messages={messages}
              taken={taken.has(item.id)}
              locked={busy || Boolean(pending)}
              onDecline={() => setDeclined((now) => new Set(now).add(item.id))}
              onAccept={() => onAccept(item)}
              onRetry={() => onRetry(item)}
              onStop={onStop}
              onRunAgain={onRunAgain}
              onShowRun={onShowRun}
              onNewAnalysis={onNewAnalysis}
              onOpenAnalysis={onOpenAnalysis}
              onShowSource={onShowSource}
              basis={basis}
            />
          ),
        )}
        {pending && (
          <>
            {pending.text && <div className="bubble-user chat-text">{pending.text}</div>}
            <div className="chat-typing" role="status">
              <span className="sr-only">The analyst is thinking</span>
              <i aria-hidden="true" />
              <i aria-hidden="true" />
              <i aria-hidden="true" />
            </div>
          </>
        )}
      </div>

      <form className="chat-form" onSubmit={submit}>
        {error && (
          <div className="composer-error" role="alert">
            {error}
            {!needsCode && !busy && !pending && (
              <button type="button" className="link-btn" onClick={onResend}>
                Try again
              </button>
            )}
          </div>
        )}
        {needsCode && (
          <div className="access-code">
            <label htmlFor="chat-access-code">Access code</label>
            <input
              id="chat-access-code"
              type="password"
              autoComplete="current-password"
              value={code}
              onChange={(event) => setCode(event.target.value)}
            />
            <button type="button" className="btn btn-primary" disabled={!code.trim()} onClick={() => onUnlock(code.trim())}>
              Unlock
            </button>
          </div>
        )}
        {busy && <p className="muted small chat-hint">The analysis is working. You can ask when it has finished.</p>}
        <div className="chat-input">
          <textarea
            ref={inputRef}
            rows={2}
            value={draft}
            placeholder={placeholder}
            aria-label="Your question"
            maxLength={2000}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) submit(event);
            }}
          />
          <button type="submit" className="icon-btn chat-send" aria-label="Send" disabled={!canSend}>
            <SendIcon size={18} />
          </button>
        </div>
      </form>
    </aside>
  );
}

/** A question of the user; the newest one can be edited and sent again. */
function Question({ text, editable, onEdit }) {
  const [draft, setDraft] = useState(null); // null: not editing
  if (draft === null || !editable) {
    return (
      <div className="chat-question">
        <div className="bubble-user chat-text">{text}</div>
        {editable && (
          <button type="button" className="icon-btn icon-btn-small" title="Edit and send again"
            aria-label="Edit your question" onClick={() => setDraft(text)}>
            <EditIcon size={15} />
          </button>
        )}
      </div>
    );
  }
  const send = (event) => {
    event.preventDefault();
    if (!draft.trim()) return;
    onEdit(draft.trim());
    setDraft(null);
  };
  return (
    <form className="chat-edit" onSubmit={send}>
      <textarea
        className="field"
        rows={3}
        maxLength={2000}
        value={draft}
        autoFocus
        aria-label="Edit your question"
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) send(event);
          if (event.key === 'Escape') {
            event.stopPropagation(); // the chat stays open
            setDraft(null);
          }
        }}
      />
      <div className="actions">
        <button type="submit" className="btn btn-primary btn-small" disabled={!draft.trim()}>Send</button>
        <button type="button" className="btn btn-small" onClick={() => setDraft(null)}>Cancel</button>
      </div>
    </form>
  );
}

function AnalystMessage({
  message, runs, messages, notPossible, shownRunId, declined, taken, locked, onDecline, onAccept, onRetry, onStop,
  onRunAgain, onShowRun, onNewAnalysis, onOpenAnalysis, onShowSource, basis,
}) {
  const unmatched = ['answer', 'offer'].includes(message.kind) ? unmatchedNumbers(message) : [];
  const unanswerable = Boolean(message.details?.unanswerable);
  const hasResult = !['failed', 'cancelled', 'rejected'].includes(message.details?.status);
  const again = locked ? null : retryKind(message, messages);
  return (
    <div className={`chat-msg ${message.kind === 'error' ? 'is-error' : ''}`}>
      {message.details?.result_of != null && (
        <div className="label">
          {unanswerable
            ? `Calculation ${message.details.result_of} is not possible`
            : hasResult ? `Result of calculation ${message.details.result_of}` : `Calculation ${message.details.result_of}`}
        </div>
      )}
      <div className="chat-text">{message.kind === 'error' ? localTimes(message.content) : message.content}</div>
      {unmatched.length > 0 && (
        <p className="chat-note">Not found {basis}, check before using: {unmatched.join(', ')}</p>
      )}
      {message.details?.sources?.length > 0 && <Sources sources={message.details.sources} onShow={onShowSource} />}
      {message.details?.result_of != null && message.run_id && hasResult && !unanswerable && (
        <ResultLink message={message} shownRunId={shownRunId} onShowRun={onShowRun} />
      )}
      {again === 'message' && (
        <button type="button" className="btn btn-small" onClick={onRetry}>
          Try again
        </button>
      )}
      {again === 'run' && (
        <RepeatRunButtons
          small
          continueFrom={continueNode(runs.find((r) => r.id === message.run_id), runs, message.details.continue_from)}
          onRunAgain={(options) => onRunAgain(message.run_id, options)}
        />
      )}
      {message.kind === 'answer' && hasResult && (
        <div className="chat-tools">
          <CopyButton text={message.content} what="this answer" />
        </div>
      )}
      {message.kind === 'calculation' && (
        <CalculationCard
          message={message}
          runs={runs}
          notPossible={notPossible.has(message.run_id)}
          shownRunId={shownRunId}
          onStop={onStop}
          onShowRun={onShowRun}
        />
      )}
      {message.kind === 'offer' && (
        <OfferCard message={message} taken={taken} declined={declined} locked={locked} onAccept={onAccept} onDecline={onDecline} />
      )}
      {message.kind === 'chart_edit' && message.details?.version != null && (
        <ChartEditCard message={message} runs={runs} messages={messages} shownRunId={shownRunId} onShowRun={onShowRun} />
      )}
      {message.kind === 'final_report' && (
        <div className="chat-card">
          <div className="row-gap">
            <span className="label">Final report</span>
            <span className="edited-tag">Version {message.details?.version}</span>
          </div>
          <p className="chat-text small">{message.details?.headline}</p>
          <button type="button" className="btn btn-small" onClick={() => onShowRun(FINAL_TAB)}>
            Show the final report
          </button>
        </div>
      )}
      {message.kind === 'new_analysis' && message.details?.analysis_id && (
        <div className="chat-card">
          <div className="label">New analysis</div>
          <p className="chat-text small">{message.details.title}</p>
          <button type="button" className="btn btn-small" onClick={() => onOpenAnalysis(message.details.analysis_id)}>
            Open the analysis
          </button>
        </div>
      )}
      {message.kind === 'new_analysis' && !message.details?.analysis_id && (
        <div className="chat-card">
          <div className="label">Suggested new analysis</div>
          <p className="chat-text">{message.details?.brief}</p>
          {declined ? (
            <p className="muted small">You continued here.</p>
          ) : (
            <div className="actions">
              <button type="button" className="btn btn-primary btn-small" onClick={() => onNewAnalysis(message.details?.brief ?? '')}>
                Start a new analysis
              </button>
              <button type="button" className="btn btn-small" onClick={onDecline}>
                No, continue here
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** What an answer about a dashboard rests on: cards of the page and stored results of analyses, with their day. */
function Sources({ sources, onShow }) {
  return (
    <ul className="chat-sources small" aria-label="Sources of this answer">
      {sources.map((source) => (
        <li key={source.card_id ?? source.run_id}>
          <button type="button" className="link-btn small" onClick={() => onShow(source)}
            title={source.type === 'card' ? 'Show it on the dashboard' : 'Open this analysis'}>
            {source.type === 'card' ? source.title : `Analysis: ${source.title}`}
          </button>
          <span className="muted">
            {source.dataset_name} · {source.data_at ? formatDay(source.data_at) : 'in progress'}
          </span>
        </li>
      ))}
    </ul>
  );
}

function CalculationCard({ message, runs, notPossible, shownRunId, onStop, onShowRun }) {
  const run = runs.find((r) => r.id === message.run_id);
  if (!run) return <div className="chat-card muted small">This calculation was removed.</div>;
  return (
    <div className="chat-card">
      <div className="row-gap wrap">
        <span className="label">Calculation {run.seq}</span>
        {!FINAL_RUN_STATUSES.has(run.status) ? (
          <RunStatusButton status={run.status} onStop={() => onStop(run.id)} />
        ) : notPossible ? (
          <StatusPill status="skipped" label="Not possible" />
        ) : (
          <StatusPill status={run.status} />
        )}
      </div>
      <p className="chat-text small">{message.details?.task ?? run.question}</p>
      {run.id === shownRunId ? (
        <p className="muted small">Shown in the workflow.</p>
      ) : (
        <button type="button" className="btn btn-small" onClick={() => onShowRun(run.id)}>
          Show this calculation
        </button>
      )}
    </div>
  );
}

// An offer is a calculation of this analysis (details.task) or, on a dashboard, a new analysis (details.brief).
const OFFER_WORDS = {
  calculation: {
    label: 'Not calculated yet', accept: 'Calculate', decline: 'No, thanks',
    taken: 'Calculating, see the calculation below.', declined: 'Not calculated.',
  },
  analysis: {
    label: 'Needs a new analysis', accept: 'Start new analysis', decline: 'Not now',
    taken: 'Started on its own page.', declined: 'Not started.',
  },
};

function OfferCard({ message, taken, declined, locked, onAccept, onDecline }) {
  const { title, task, brief, dataset_name: dataset } = message.details ?? {};
  const words = brief ? OFFER_WORDS.analysis : OFFER_WORDS.calculation;
  return (
    <div className="chat-card">
      <div className="label">{title ? `${words.label}: ${title}` : words.label}</div>
      <p className="chat-text small">{brief ?? task}</p>
      {dataset && <p className="muted small">Data source: {dataset}</p>}
      {taken && <p className="muted small">{words.taken}</p>}
      {!taken && declined && <p className="muted small">{words.declined}</p>}
      {!taken && !declined && (
        <div className="actions">
          <button type="button" className="btn btn-primary btn-small" disabled={locked} onClick={onAccept}>
            {words.accept}
          </button>
          <button type="button" className="btn btn-small" onClick={onDecline}>
            {words.decline}
          </button>
        </div>
      )}
    </div>
  );
}

function ChartEditCard({ message, runs, messages, shownRunId, onShowRun }) {
  const run = runs.find((r) => r.id === message.run_id);
  if (!run) return null;
  return (
    <div className="chat-card">
      <div className="row-gap">
        <span className="label">Charts changed</span>
        <span className="edited-tag">Version {message.details.version}</span>
      </div>
      <p className="chat-text small">{runLabel(run, messages)}</p>
      {run.id === shownRunId ? (
        <p className="muted small">See the report in the middle. Undo and Reset are under its charts.</p>
      ) : (
        <button type="button" className="btn btn-small" onClick={() => onShowRun(run.id)}>
          Show the report
        </button>
      )}
    </div>
  );
}

function ResultLink({ message, shownRunId, onShowRun }) {
  if (message.run_id === shownRunId) return <p className="muted small">The full report is in the middle.</p>;
  return (
    <button type="button" className="btn btn-small" onClick={() => onShowRun(message.run_id)}>
      Show the full report
    </button>
  );
}
