import { useCallback, useEffect, useRef, useState } from 'react';

import { isValidAccessCode, setAccessCode } from '../api/client';
import { mergeMessages } from './chat';

/**
 * A recorded chat: its messages, and send() that asks the analyst. `id` says which chat it is
 * (null: none). `calls` are its requests (useAnalysisChat, useDashboardChat), each returning { items }:
 *   list(id)
 *   send(id, text, { shown, offerId, combine, retryId, editOf })
 * While the answer is on its way, `pending` is { text, editOf }: the user's words, shown at once
 * (text null when a recorded question is tried again: it is in the chat already).
 */
export function useChat(chatId, calls) {
  const [messages, setMessages] = useState([]);
  const [pending, setPending] = useState(null);
  const [error, setError] = useState(null);
  const [needsCode, setNeedsCode] = useState(false);
  const current = useRef(chatId);
  const unsent = useRef(null); // the request that failed, to send it again

  const load = useCallback((id) => {
    calls
      .list(id)
      .then((page) => {
        if (current.current === id) setMessages((now) => mergeMessages(now, page.items));
      })
      .catch((err) => {
        if (current.current === id) setError(err.message);
      });
  }, [calls]);

  useEffect(() => {
    current.current = chatId;
    setMessages([]);
    setPending(null);
    setError(null);
    if (chatId) load(chatId);
  }, [chatId, load]);

  /** Read the chat again (e.g. a calculation ended and posted its result). */
  const reload = useCallback(() => {
    if (chatId) load(chatId);
  }, [chatId, load]);

  /**
   * Returns the answer message, or null when the question was not accepted.
   * shown: what is open on screen (a result tab, a branch). offerId: press the button of that
   * offer instead; combine: press "Combine results" instead (text is what the chat shows);
   * retryId: try the question behind that error message again (text is null);
   * editOf: the message id of the newest question, which text replaces.
   */
  const send = useCallback(
    async (text, { shown = null, offerId = null, combine = false, retryId = null, editOf = null } = {}) => {
      const id = chatId;
      const options = { shown, offerId, combine, retryId, editOf };
      setPending({ text, editOf });
      setError(null);
      try {
        const page = await calls.send(id, text, options);
        if (current.current !== id) return null;
        setMessages((now) => mergeMessages(now, page.items));
        setNeedsCode(false);
        unsent.current = null;
        return page.items.at(-1) ?? null;
      } catch (err) {
        if (current.current !== id) return null;
        unsent.current = [text, options];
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
    [chatId, calls],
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

  /** "Try again" under an error of the analyst; returns the new answer. */
  const retry = useCallback((message, shown) => send(null, { retryId: message.id, shown }), [send]);

  return { messages, pending, error, needsCode, send, retry, resend, unlock, reload };
}
