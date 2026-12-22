import { useCallback, useEffect, useRef, useState } from 'react';

import { buildPlan, discardPlan, getPlan, planDashboard, retryPlanItem } from '../api/client';
import { NEEDS_CODE } from '../components/format';
import { landed } from './plan';

const POLL_MS = 3000;

/**
 * The plan of the open dashboard (view.plan) and what can be done with it. While the dashboard is
 * built it asks the server every few seconds how far it is; onLanded: a result has reached the
 * dashboard, or the plan has ended, so the page reads its cards again.
 */
export function useDashboardPlan(id, view, onLanded) {
  const [plan, setPlan] = useState(null);
  const [busy, setBusy] = useState(null); // 'plan' | 'build' | 'retry' | 'discard' while the server works
  const [error, setError] = useState(null);
  const shown = useRef('');

  useEffect(() => {
    if (!view) return;
    shown.current = landed(view.plan);
    setPlan(view.plan);
  }, [view]);

  const take = useCallback((next) => {
    setPlan(next);
    if (landed(next) === shown.current) return;
    shown.current = landed(next);
    onLanded();
  }, [onLanded]);

  const building = plan?.status === 'building';
  useEffect(() => {
    if (!building) return undefined;
    let current = true;
    const timer = setInterval(() => {
      getPlan(id).then((next) => current && take(next)).catch(() => {}); // the next try is seconds away
    }, POLL_MS);
    return () => {
      current = false;
      clearInterval(timer);
    };
  }, [id, building, take]);

  const act = useCallback(async (what, call) => {
    setBusy(what);
    setError(null);
    try {
      take(await call());
      return true;
    } catch (err) {
      setError(err.status === 401 ? NEEDS_CODE : err.message);
      return false;
    } finally {
      setBusy(null);
    }
  }, [take]);

  return {
    plan,
    busy,
    error,
    propose: (brief) => act('plan', () => planDashboard(id, brief)),
    build: (items) => act('build', () => buildPlan(id, items)),
    retry: (item) => act('retry', () => retryPlanItem(id, item)),
    discard: () => act('discard', async () => {
      await discardPlan(id);
      return null;
    }),
  };
}
