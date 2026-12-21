// The analysis chat without React: what the panel and the robot button decide on.

import { FINAL_RUN_STATUSES } from './runState';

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
