import { useCallback } from 'react';

import { acceptDashboardOffer, listDashboardMessages, retryDashboardMessage, sendDashboardMessage } from '../api/client';
import { useChat } from './useChat';

const CALLS = {
  list: listDashboardMessages,
  send(id, text, { offerId, retryId, editOf }) {
    if (retryId != null) return retryDashboardMessage(id, retryId);
    if (offerId != null) return acceptDashboardOffer(id, offerId);
    return sendDashboardMessage(id, text, editOf);
  },
};

/** The chat of one dashboard (useChat). */
export function useDashboardChat(dashboardId) {
  const chat = useChat(dashboardId, CALLS);
  const { send } = chat;
  /** The "Start new analysis" button of an offer (no LLM call); returns the message with the new analysis. */
  const accept = useCallback((offer) => send('Yes, start the analysis.', { offerId: offer.id }), [send]);
  return { ...chat, accept };
}
