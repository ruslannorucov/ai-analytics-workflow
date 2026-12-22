import { useCallback, useEffect, useRef, useState } from 'react';

import { acceptOffer, combineResults, isValidAccessCode, listMessages, retryMessage, sendMessage, setAccessCode } from '../api/client';
import { mergeMessages } from './chat';

/**
 * The chat of one analysis: its messages, and send() that asks the analyst.
 * While the answer is on its way, `pending` is { text, editOf }: the user's words, shown at once
 * (text null when a recorded question is tried again: it is in the chat already).
 */
export function useAnalysisChat(analysisId) {
  const [messages, setMessages] = useState([]);
  const [pending, setPending] = useState(null);
  const [error, setError] = useState(null);
  const [needsCode, setNeedsCode] = useState(false);
  const current = useRef(analysisId);
  const unsent = useRef(null); // the request that failed, to send it again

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
   * instead; combine: press "Combine results" instead (text is what the chat shows);
   * retryId: try the question behind that error message again (text is null);
   * editOf: the message id of the newest question, which text replaces.
   */
  const send = useCallback(
    async (text, { runId = null, offerId = null, combine = false, retryId = null, editOf = null } = {}) => {
      const id = analysisId;
      setPending({ text, editOf });
      setError(null);
      try {
        let page;
        if (combine) page = await combineResults(id);
        else if (retryId != null) page = await retryMessage(id, retryId, runId);
        else if (offerId != null) page = await acceptOffer(id, offerId);
        else page = await sendMessage(id, text, runId, editOf);
        if (current.current !== id) return null;
        setMessages((now) => mergeMessages(now, page.items));
        setNeedsCode(false);
        unsent.current = null;
        return page.items.at(-1) ?? null;
      } catch (err) {
        if (current.current !== id) return null;
        unsent.current = [text, { runId, offerId, combine, retryId, editOf }];
        if (err.status === 401) {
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

  /** Send the request that failed again (e.g. the connection was lost). */
  const resend = useCallback(() => (unsent.current ? send(...unsent.current) : null), [send]);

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
      return resend();
    },
    [resend],
  );

  /** The "Calculate" button of an offer (no LLM call); returns the calculation message. */
  const accept = useCallback((offer) => send('Yes, calculate it.', { offerId: offer.id }), [send]);
  /** "Try again" under an error of the analyst; returns the new answer. */
  const retry = useCallback((message, runId) => send(null, { retryId: message.id, runId }), [send]);
  /** The "Combine results" button: the Report Agent writes the final report; returns its message. */
  const combine = useCallback(() => send('Combine the results into a final report.', { combine: true }), [send]);

  return { messages, pending, error, needsCode, send, accept, combine, retry, resend, unlock, reload };
}
