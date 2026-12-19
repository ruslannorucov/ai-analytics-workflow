import { useEffect, useState } from 'react';

import { EVENT_TYPES } from '../state/runState';
import { getRun, runEventsUrl } from './client';

/**
 * Follows one run: its record (GET /runs/{id}) and its events (SSE).
 *
 * EventSource is the browser's built-in SSE client. It keeps one HTTP response
 * open and calls our listener for every "event:" block the server writes. If
 * the connection drops it reconnects by itself and sends Last-Event-ID, so the
 * server continues after the last event we got. A finished run is replayed
 * from the start the same way.
 */
export function useRunStream(runId) {
  const [run, setRun] = useState(null);
  const [events, setEvents] = useState([]);
  const [connection, setConnection] = useState('idle'); // connecting | open | reconnecting | closed | failed
  const [error, setError] = useState(null);

  useEffect(() => {
    setRun(null);
    setEvents([]);
    setError(null);
    if (!runId) {
      setConnection('idle');
      return undefined;
    }
    let active = true;
    getRun(runId)
      .then((record) => active && setRun(record))
      .catch((err) => active && setError(err.message));

    setConnection('connecting');
    const source = new EventSource(runEventsUrl(runId));
    const onEvent = (message) => {
      const event = JSON.parse(message.data);
      // Events arrive in order; skip one we already have (e.g. after a reconnect).
      setEvents((previous) => (previous.length && previous[previous.length - 1].seq >= event.seq ? previous : [...previous, event]));
      if (event.event_type === 'run_completed') {
        // The server ends the stream after run_completed. Close it here too,
        // otherwise EventSource would reconnect and ask again.
        source.close();
        setConnection('closed');
      }
    };
    EVENT_TYPES.forEach((type) => source.addEventListener(type, onEvent));
    source.onopen = () => setConnection('open');
    source.onerror = () => setConnection(source.readyState === EventSource.CLOSED ? 'failed' : 'reconnecting');

    return () => {
      active = false;
      source.close();
    };
  }, [runId]);

  return { run, events, connection, error };
}
