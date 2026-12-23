import { useCallback, useEffect, useRef, useState } from 'react';

import { getFiltered, getFilterOptions } from '../api/client';
import { keep, onlyCards, readKept, sameActive, sameNumbers, savedFilters } from './filters';

const WAIT_MS = 350; // several ticks in a list become one request

/**
 * The filters somebody looks through. view: the stored dashboard (null while it loads).
 *
 *   active    { filters, cards } as set now; the saved ones when nothing was changed
 *   click     { card_id, value } of the bar or point that filters the other cards, or null
 *   changed   the filters, or the steps of the slicer, differ from the saved ones
 *   shown     the dashboard to show: the stored one, or the filtered one of the server
 *
 * While new numbers are on their way the page keeps the ones before (busy), so nothing jumps.
 */
export function useDashboardFilters(id, view) {
  const [options, setOptions] = useState(null);
  const [chosen, setChosen] = useState(() => readKept(id)); // null: the saved ones
  const [click, setClick] = useState(null);
  const [filtered, setFiltered] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const newest = useRef(0);

  useEffect(() => {
    setChosen(readKept(id));
    setClick(null);
    setFiltered(null);
    setOptions(null);
  }, [id]);

  const cardIds = view?.cards.map((card) => card.id).join();
  useEffect(() => {
    if (!cardIds) return undefined;
    let current = true;
    getFilterOptions(id)
      .then((loaded) => current && setOptions(loaded))
      .catch(() => {}); // the dashboard works without filters too
    return () => {
      current = false;
    };
  }, [id, cardIds]);

  const saved = view && savedFilters(view);
  const active = view && chosen ? onlyCards(chosen, view.cards) : saved;
  const changed = Boolean(view) && !sameActive(active, saved);
  const clicked = click && view?.cards.some((card) => card.id === click.card_id) ? click : null;
  const wanted = view && (clicked || !sameNumbers(active, saved)) ? JSON.stringify({ ...active, click: clicked }) : null;

  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const turn = ++newest.current;
    setError(null);
    if (!wanted) {
      setFiltered(null);
      setBusy(false);
      return undefined;
    }
    setBusy(true);
    const timer = setTimeout(() => {
      getFiltered(id, wanted)
        .then((loaded) => turn === newest.current && setFiltered(loaded))
        .catch((err) => turn === newest.current && setError(err.message))
        .finally(() => turn === newest.current && setBusy(false));
    }, WAIT_MS);
    return () => clearTimeout(timer);
  }, [id, wanted, view, attempt]);

  const change = useCallback((next) => {
    setChosen(next);
    keep(id, next);
  }, [id]);
  /** Back to the saved filters. */
  const reset = useCallback(() => {
    change(null);
    setClick(null);
  }, [change]);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  return {
    options, active, changed, click: clicked, setClick, change, reset, retry, busy, error,
    shown: wanted ? filtered ?? view : view,
    request: wanted ? { ...active, click: clicked } : null, // for the chat: null means the saved ones
  };
}
