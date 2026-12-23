import { useCallback, useEffect, useRef, useState } from 'react';

import { acceptDashboardOffer, listDashboardMessages, retryDashboardMessage, sendDashboardMessage } from '../api/client';
import { useChat } from './useChat';

/**
 * The chat of one dashboard (useChat). filters: those that are set on the page now ({ filters, cards, click },
 * null: the saved ones), so that the answers are about the numbers the user sees.
 */
export function useDashboardChat(dashboardId, filters = null) {
  const active = useRef(filters);
  useEffect(() => {
    active.current = filters;
  });
  // One object for the life of the page: other calls would load the chat again.
  const [calls] = useState(() => ({
    list: listDashboardMessages,
    send(id, text, { offerId, retryId, editOf }) {
      if (retryId != null) return retryDashboardMessage(id, retryId, active.current);
      if (offerId != null) return acceptDashboardOffer(id, offerId);
      return sendDashboardMessage(id, text, editOf, active.current);
    },
  }));
  const chat = useChat(dashboardId, calls);
  const { send } = chat;
  /** The "Start new analysis" button of an offer (no LLM call); returns the message with the new analysis. */
  const accept = useCallback((offer) => send('Yes, start the analysis.', { offerId: offer.id }), [send]);
  return { ...chat, accept };
}
