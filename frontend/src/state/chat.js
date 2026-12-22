// The analysis chat without React: what the panel and the robot button decide on.

import { endedWithoutResult, FINAL_RUN_STATUSES } from './runState';

export const DEFAULT_INVITATION = 'Questions about this result? Ask your analyst.';

/** The Insight Agent's invitation, in the language of the analysis (older reports have none). */
export const invitationText = (report) => report?.chat_invitation?.trim() || DEFAULT_INVITATION;

/** A run of the analysis is still working: the chat waits until it has finished. */
export const isAnalysisBusy = (runs) => runs.some((run) => !FINAL_RUN_STATUSES.has(run.status));

/** Messages by id, in chat order (seq); later copies of a message win. */
export function mergeMessages(current, incoming) {
  const byId = new Map(current.map((m) => [m.id, m]));
  for (const message of incoming) byId.set(message.id, message);
  return [...byId.values()].sort((a, b) => a.seq - b.seq);
}

/**
 * The chat as it is shown. An edited question (details.edit_of) replaces the old one and all
 * that followed it: those become one { id, replaced: [messages] } item in front of the new
 * question, which the panel folds. The other items are the messages themselves.
 */
export function chatItems(messages) {
  const items = [];
  for (const message of messages) {
    const start = message.details?.edit_of != null ? items.findIndex((item) => item.id === message.details.edit_of) : -1;
    if (start >= 0) {
      const old = items.splice(start);
      const before = items.at(-1)?.replaced ? items.pop().replaced : []; // the question was edited before
      items.push({ id: `replaced-${message.id}`, replaced: [...before, ...old] });
    }
    items.push(message);
  }
  return items;
}

/** The question the user can edit: the newest one, when the user wrote it (not a button). null: none. */
export function editableQuestion(items) {
  const question = items.findLast((item) => item.role === 'user');
  return question && !question.details?.button ? question : null;
}

/** Where the run could continue (its node id): only while no later run of the analysis has started. */
export function continueNode(run, runs, continueFrom) {
  if (!run || !continueFrom) return null;
  return runs.some((other) => other.seq > run.seq && other.started_at) ? null : continueFrom;
}

const LABEL_MAX = 42;

/**
 * Where a calculation came from: the chat's calculation message for the run and the
 * user's question just before it (for a calculation that was run again: the question of the
 * first try). null for the run of the brief (or an unknown run).
 */
export function calculationSource(messages, runId) {
  const index = messages.findIndex((m) => m.kind === 'calculation' && m.run_id === runId);
  if (index < 0) return null;
  const calculation = messages[index];
  const { retry_of: retryOf } = calculation.details ?? {};
  const first = retryOf && retryOf !== runId ? calculationSource(messages.slice(0, index), retryOf) : null;
  if (first) return first;
  const question = messages.slice(0, index).reverse().find((m) => m.role === 'user');
  return { title: calculation.details?.title || null, task: calculation.details?.task ?? null, question: question?.content ?? null };
}

/** The name of a run on its chip: the brief's run is the main analysis, a chat calculation says what it calculates. */
export function runLabel(run, messages) {
  // A tab is named after its question: the chat's short title for a calculation.
  const text = (run.trigger === 'initial' ? run.question : calculationSource(messages, run.id)?.title || run.question)
    || 'Calculation';
  return text.length > LABEL_MAX ? `${text.slice(0, LABEL_MAX - 1).trimEnd()}…` : text;
}

/** The run of the brief: the newest one with a result, or the newest try when none has one. */
export function mainRun(runs) {
  const tries = runs.filter((run) => run.trigger === 'initial');
  return tries.findLast((run) => !endedWithoutResult(run.status)) ?? tries.at(-1) ?? runs[0];
}

/** Why a result tab has no result, in a word or two ('' when it has one, or still works). */
export function runNote(run, messages) {
  if (unanswerableRuns(messages).has(run.id)) return 'Not possible';
  return { failed: 'Failed', cancelled: 'Stopped', rejected: 'Rejected' }[run.status] ?? '';
}

/** What "again" can repeat for the newest message: 'message' (an unanswered question), 'run' or null. */
export function retryKind(message, messages) {
  if (message.id !== messages.at(-1)?.id) return null; // the chat went on
  if (message.details?.result_of != null) {
    return message.run_id && !message.details.unanswerable && endedWithoutResult(message.details.status) ? 'run' : null;
  }
  return message.kind === 'error' && !message.run_id ? 'message' : null;
}

/** Offers of a calculation that were taken (by the button or a yes in the chat), by message id. */
export const takenOffers = (messages) =>
  new Set(messages.map((m) => m.details?.offer).filter((id) => id != null));

/**
 * The newest chart change the chat saved for a run (its message id, 0 for none): the
 * report reads its charts again when this changes.
 */
export function chartEditMark(messages, runId) {
  const edits = messages.filter((m) => m.kind === 'chart_edit' && m.run_id === runId && m.details?.version != null);
  return edits.at(-1)?.id ?? 0;
}

/** The tab of the final report (next to the result tabs, which are run ids). */
export const FINAL_TAB = 'final';

/** The newest final report message (its id, 0 for none): the final report is read again when this changes. */
export const finalReportMark = (messages) => messages.filter((m) => m.kind === 'final_report').at(-1)?.id ?? 0;

/** Runs that ended with a report the final report can combine (of a question that ran again: the newest). */
export const resultRuns = (runs, messages) => {
  const notPossible = unanswerableRuns(messages);
  const withReport = runs.filter((run) => ['completed', 'needs_review'].includes(run.status) && !notPossible.has(run.id));
  const newest = new Map(withReport.map((run) => [run.question, run.id]));
  return withReport.filter((run) => newest.get(run.question) === run.id);
};

/** Numbers of an answer that our code found nowhere in the analysis. */
export const unmatchedNumbers = (message) => message.details?.number_check?.unmatched ?? [];

// The invitation bubble shows once per analysis, remembered in this browser.
const SEEN_KEY = 'chatInvitationsSeen';
const SEEN_MAX = 200;

function readSeen(storage) {
  try {
    const list = JSON.parse(storage?.getItem(SEEN_KEY) ?? '[]');
    return Array.isArray(list) ? list : [];
  } catch {
    return [];
  }
}

export function invitationSeen(analysisId, storage = globalThis.localStorage) {
  return readSeen(storage).includes(analysisId);
}

export function markInvitationSeen(analysisId, storage = globalThis.localStorage) {
  const list = readSeen(storage).filter((id) => id !== analysisId);
  list.push(analysisId);
  try {
    storage?.setItem(SEEN_KEY, JSON.stringify(list.slice(-SEEN_MAX)));
  } catch {
    // no storage (private mode): the bubble may show again next time
  }
}

/**
 * Chat calculations the data could not answer (e.g. a person looked up by a masked name).
 * Their run failed, but in the chat they are an answer, not an error: "Not possible".
 */
export const unanswerableRuns = (messages) =>
  new Set(messages.filter((m) => m.details?.unanswerable && m.run_id).map((m) => m.run_id));
