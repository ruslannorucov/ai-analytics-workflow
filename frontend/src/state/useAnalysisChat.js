import { useCallback, useEffect, useRef, useState } from 'react';

import { isValidAccessCode, listMessages, sendMessage, setAccessCode } from '../api/client';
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

  useEffect(() => {
    current.current = analysisId;
    setMessages([]);
    setPending(null);
    setError(null);
    if (!analysisId) return;
    listMessages(analysisId)
      .then((page) => {
        if (current.current === analysisId) setMessages((now) => mergeMessages(now, page.items));
      })
      .catch((err) => {
        if (current.current === analysisId) setError(err.message);
      });
  }, [analysisId]);

  /** Returns the answer message, or null when the question was not accepted. */
  const send = useCallback(
    async (text) => {
      const id = analysisId;
      setPending(text);
      setError(null);
      try {
        const page = await sendMessage(id, text);
        if (current.current !== id) return null;
        setMessages((now) => mergeMessages(now, page.items));
        setNeedsCode(false);
        return page.items.at(-1) ?? null;
      } catch (err) {
        if (current.current !== id) return null;
        if (err.status === 401) {
          refused.current = text;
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
      const text = refused.current;
      refused.current = null;
      return text ? send(text) : null;
    },
    [send],
  );

  return { messages, pending, error, needsCode, send, unlock };
}
