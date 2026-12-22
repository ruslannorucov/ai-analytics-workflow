import { useCallback } from 'react';

import { acceptOffer, combineResults, listMessages, retryMessage, sendMessage } from '../api/client';
import { useChat } from './useChat';

const CALLS = {
  list: listMessages,
  send(id, text, { shown, offerId, combine, retryId, editOf }) {
    if (combine) return combineResults(id);
    if (retryId != null) return retryMessage(id, retryId, shown);
    if (offerId != null) return acceptOffer(id, offerId);
    return sendMessage(id, text, shown, editOf);
  },
};

/** The chat of one analysis (useChat). `shown` is the id of the run whose tab is open. */
export function useAnalysisChat(analysisId) {
  const chat = useChat(analysisId, CALLS);
  const { send } = chat;
  /** The "Calculate" button of an offer (no LLM call); returns the calculation message. */
  const accept = useCallback((offer) => send('Yes, calculate it.', { offerId: offer.id }), [send]);
  /** The "Combine results" button: the Report Agent writes the final report; returns its message. */
  const combine = useCallback(() => send('Combine the results into a final report.', { combine: true }), [send]);
  return { ...chat, accept, combine };
}
