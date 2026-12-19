import { useCallback, useEffect, useState } from 'react';

// Shortest and longest pause between two replayed events. A real run can wait
// minutes for an approval; the replay keeps the order of events and shortens
// the pauses, so a whole run plays in a few seconds.
const MIN_GAP_MS = 150;
const MAX_GAP_MS = 900;

/**
 * Replays recorded events one by one. Returns how many events to show (null = all)
 * and controls. Nothing is invented: the replay shows a prefix of the real events.
 */
export function useReplay(events, resetKey) {
  const [count, setCount] = useState(null);

  useEffect(() => setCount(null), [resetKey]);

  useEffect(() => {
    if (count === null) return undefined;
    if (count >= events.length) {
      setCount(null); // finished: back to the live view
      return undefined;
    }
    const gap = count === 0 ? MIN_GAP_MS : Date.parse(events[count].created_at) - Date.parse(events[count - 1].created_at);
    const timer = setTimeout(() => setCount(count + 1), Math.min(MAX_GAP_MS, Math.max(MIN_GAP_MS, gap)));
    return () => clearTimeout(timer);
  }, [count, events]);

  const start = useCallback(() => setCount(0), []);
  const stop = useCallback(() => setCount(null), []);
  return { replaying: count !== null, visibleCount: count, start, stop };
}
