import { useCallback, useEffect, useRef, useState } from 'react';

import { acceptOffer, combineResults, isValidAccessCode, listMessages, sendMessage, setAccessCode } from '../api/client';
import { mergeMessages } from './chat';

/**
 * The chat of one analysis: its messages, and send() that asks the analyst.
 * While the answer is on its way, `pending` holds the user's text (shown at once).
 */
export function useAnalysisChat(analysisId) {
  const [messages, setMessages] = useState([]);
  const [pending, setPending] = useState(null);
  const [error, setError] = useState(null);
  const [needsCode, setNeedsCode] = useState(false);
  const current = useRef(analysisId);
  const refused = useRef(null); // the question the server refused for want of an access code

  const load = useCallback((id) => {
    listMessages(id)
      .then((page) => {
        if (current.current === id) setMessages((now) => mergeMessages(now, page.items));
      })
      .catch((err) => {
        if (current.current === id) setError(err.message);
      });
  }, []);

  useEffect(() => {
    current.current = analysisId;
    setMessages([]);
    setPending(null);
    setError(null);
    if (analysisId) load(analysisId);
  }, [analysisId, load]);

  /** Read the chat again (e.g. a calculation ended and posted its result). */
  const reload = useCallback(() => {
    if (analysisId) load(analysisId);
  }, [analysisId, load]);

  /**
   * Returns the answer message, or null when the question was not accepted.
   * runId: the result tab open on screen. offerId: press "Calculate" on that offer
   * instead; combine: press "Combine results" instead (text is what the chat shows).
   */
  const send = useCallback(
    async (text, { runId = null, offerId = null, combine = false } = {}) => {
      const id = analysisId;
      setPending(text);
      setError(null);
      try {
        let page;
        if (combine) page = await combineResults(id);
        else if (offerId != null) page = await acceptOffer(id, offerId);
        else page = await sendMessage(id, text, runId);
        if (current.current !== id) return null;
        setMessages((now) => mergeMessages(now, page.items));
        setNeedsCode(false);
        return page.items.at(-1) ?? null;
      } catch (err) {
        if (current.current !== id) return null;
        if (err.status === 401) {
          refused.current = [text, { runId, offerId, combine }];
          setAccessCode('');
          setNeedsCode(true);
          setError('Asking the analyst on this demo needs an access code.');
        } else {
          setError(err.message);
        }
        return null;
      } finally {
        if (current.current === id) setPending(null);
      }
    },
    [analysisId],
  );

  /** Save the access code in this browser and ask the refused question again. */
  const unlock = useCallback(
    (code) => {
      if (!isValidAccessCode(code)) {
        setError('Access codes use only Latin letters, digits and symbols, without spaces.');
        return;
      }
      setAccessCode(code);
      setNeedsCode(false);
      setError(null);
      const args = refused.current;
      refused.current = null;
      return args ? send(...args) : null;
    },
    [send],
  );

  /** The "Calculate" button of an offer (no LLM call); returns the calculation message. */
  const accept = useCallback((offer) => send('Yes, calculate it.', { offerId: offer.id }), [send]);
  /** The "Combine results" button: the Report Agent writes the final report; returns its message. */
  const combine = useCallback(() => send('Combine the results into a final report.', { combine: true }), [send]);

  return { messages, pending, error, needsCode, send, accept, combine, unlock, reload };
}
