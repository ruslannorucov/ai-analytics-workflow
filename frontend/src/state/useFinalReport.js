import { useEffect, useState } from 'react';

import { getFinalReport } from '../api/client';

/**
 * The newest final report of an analysis (null: never combined). mark: the chat message
 * that announced the newest version (0: none, so nothing to ask for); runsKey changes
 * when a result finished (new_results changes).
 */
export function useFinalReport(analysisId, mark, runsKey) {
  const [final, setFinal] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    if (!analysisId || !mark) return undefined;
    let live = true;
    setError(null);
    getFinalReport(analysisId)
      .then((value) => live && setFinal({ ...value, analysisId }))
      .catch((exc) => {
        if (!live) return;
        if (exc.status === 404) setFinal(null);
        else setError(exc.message);
      });
    return () => {
      live = false;
    };
  }, [analysisId, mark, runsKey]);
  return { final: mark && final?.analysisId === analysisId ? final : null, error };
}
