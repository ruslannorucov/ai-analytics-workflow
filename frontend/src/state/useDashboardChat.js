import { useCallback, useMemo } from 'react';

import { acceptDashboardOffer, listDashboardMessages, retryDashboardMessage, sendDashboardMessage } from '../api/client';
import { useChat } from './useChat';

/**
 * The chat of one day of a dashboard (useChat): every day has its own, next to its numbers.
 * `shown` is the branch chosen on screen (null: all).
 */
export function useDashboardChat(dashboardId, day) {
  const calls = useMemo(
    () => ({
      list: () => listDashboardMessages(dashboardId, day),
      send(_id, text, { shown, offerId, retryId, editOf }) {
        if (retryId != null) return retryDashboardMessage(dashboardId, day, retryId, shown);
        if (offerId != null) return acceptDashboardOffer(dashboardId, day, offerId);
        return sendDashboardMessage(dashboardId, day, text, shown, editOf);
      },
    }),
    [dashboardId, day],
  );
  const chat = useChat(day ? `${dashboardId}/${day}` : null, calls);
  const { send } = chat;
  /** The "Start new analysis" button of an offer (no LLM call); returns the message with the new analysis. */
  const accept = useCallback((offer) => send('Yes, start the analysis.', { offerId: offer.id }), [send]);
  return { ...chat, accept };
}
