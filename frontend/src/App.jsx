import { useCallback, useEffect, useMemo, useState } from 'react';

import {
  createAnalysis,
  deleteAnalysis,
  getAccessCode,
  getAnalysis,
  getHealth,
  getRun,
  getWorkflow,
  listAnalyses,
  listDatasets,
  setAccessCode,
} from './api/client';
import { useRunStream } from './api/useRunStream';
import AnalysisView from './components/AnalysisView';
import Header from './components/Header';
import NewAnalysis from './components/NewAnalysis';
import { Notice } from './components/Notice';
import Sidebar from './components/Sidebar';
import { analysisHash, parseHash } from './state/location';
import { buildRunState } from './state/runState';
import { useDataset } from './state/useDataset';
import { useReplay } from './state/useReplay';
import { useTheme } from './state/useTheme';

/**
 * The whole screen: analyses on the left, the open analysis (or a new one) in the middle.
 * The right side is kept for the analysis chat (M1 PR 5).
 */
export default function App() {
  const [theme, setTheme] = useTheme();
  const [workflow, setWorkflow] = useState(null);
  const [health, setHealth] = useState(null);
  const [datasets, setDatasets] = useState(null); // { default, items } from GET /datasets
  const [dataset, selectDataset] = useDataset(datasets); // the dataset of the next analysis
  const [analyses, setAnalyses] = useState([]);
  const [analysisId, setAnalysisId] = useState(() => parseHash(window.location.hash).analysis);
  const [analysis, setAnalysis] = useState(null); // GET /analyses/{id}: the analysis with its runs
  const [pickedRunId, setPickedRunId] = useState(null); // null = the latest run of the analysis
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState(null);
  const [needsCode, setNeedsCode] = useState(false); // public demo: the server asked for an access code
  const [loadError, setLoadError] = useState(null);
  const [sideOpen, setSideOpen] = useState(false); // phone/tablet only: the sidebar as a drawer

  // -- data ---------------------------------------------------------------------------------
  const refreshAnalyses = useCallback(() => {
    listAnalyses()
      .then((page) => {
        setAnalyses(page.items);
        setLoadError(null);
      })
      .catch((err) => setLoadError(err.message));
  }, []);

  const refreshAnalysis = useCallback((id) => {
    if (!id) return;
    getAnalysis(id)
      .then((detail) => setAnalysis((current) => (current && current.id !== id ? current : detail)))
      .catch((err) => setLoadError(err.status === 404 ? 'This analysis does not exist or was deleted.' : err.message));
  }, []);

  useEffect(() => {
    getWorkflow().then(setWorkflow).catch((err) => setLoadError(err.message));
    getHealth().then(setHealth).catch(() => setHealth(null));
    listDatasets().then(setDatasets).catch((err) => setLoadError(err.message));
    refreshAnalyses();
    // An older link to one run (#run=<id>) opens that run inside its analysis.
    const { run } = parseHash(window.location.hash);
    if (run) {
      getRun(run)
        .then((record) => {
          setAnalysisId(record.analysis_id);
          setPickedRunId(record.id);
        })
        .catch(() => setLoadError('This run does not exist or was deleted.'));
    }
  }, [refreshAnalyses]);

  useEffect(() => {
    setAnalysis((current) => (current?.id === analysisId ? current : null));
    refreshAnalysis(analysisId);
  }, [analysisId, refreshAnalysis]);

  const runs = analysis?.id === analysisId ? analysis.runs : [];
  const runId = (runs.some((r) => r.id === pickedRunId) ? pickedRunId : runs.at(-1)?.id) ?? null;

  const stream = useRunStream(runId);
  const replay = useReplay(stream.events, runId);
  const events = replay.replaying ? stream.events.slice(0, replay.visibleCount) : stream.events;
  const state = useMemo(() => buildRunState(stream.run, events), [stream.run, events]);

  // An opened analysis brings its dataset along: the next analysis starts on the same data.
  const analysisDataset = analysis?.id === analysisId ? analysis?.dataset : null;
  useEffect(() => {
    if (analysisDataset) selectDataset(analysisDataset);
  }, [analysisDataset, selectDataset]);

  // Keep the list and the open analysis in step with the run's status.
  useEffect(() => {
    if (!analysisId || replay.replaying) return;
    refreshAnalyses();
    refreshAnalysis(analysisId);
  }, [analysisId, state.status, replay.replaying, refreshAnalyses, refreshAnalysis]);

  // The URL remembers the open analysis, so a refresh or a shared link reopens it.
  useEffect(() => {
    const target = analysisHash(analysisId);
    if (window.location.hash !== target) window.history.replaceState(null, '', target || ' ');
  }, [analysisId]);

  // -- actions ------------------------------------------------------------------------------
  const openAnalysis = useCallback((id) => {
    setAnalysisId(id);
    setPickedRunId(null);
    setSideOpen(false);
    setSendError(null);
    setLoadError(null);
  }, []);

  const newAnalysis = useCallback(
    (brief = '') => {
      openAnalysis(null);
      setDraft(brief);
    },
    [openAnalysis],
  );

  const start = useCallback(async () => {
    const brief = draft.trim();
    if (brief.length < 3 || sending) return;
    setSending(true);
    setSendError(null);
    try {
      const created = await createAnalysis(brief, dataset?.id);
      const { run, ...record } = created;
      setAnalysis({ ...record, runs: [run] });
      setDraft('');
      openAnalysis(created.id);
      refreshAnalyses();
    } catch (err) {
      if (err.status === 401) {
        const hadCode = Boolean(getAccessCode());
        setAccessCode('');
        setNeedsCode(true);
        setSendError(
          hadCode
            ? 'That access code is not right.'
            : 'Starting an analysis on this demo needs an access code. You can still open and replay the analyses in the list.',
        );
      } else {
        setSendError(err.message);
      }
    } finally {
      setSending(false);
    }
  }, [draft, sending, dataset, openAnalysis, refreshAnalyses]);

  // The access code is saved in this browser, then the analysis is started again.
  const unlock = useCallback(
    (code) => {
      // Browsers send only plain ASCII in a header: a letter like ə or ş would fail as "not reachable".
      if (!/^[\x21-\x7E]+$/.test(code)) {
        setSendError('Access codes use only Latin letters, digits and symbols, without spaces.');
        return;
      }
      setAccessCode(code);
      setNeedsCode(false);
      setSendError(null);
      start();
    },
    [start],
  );

  // Errors are shown by the sidebar, next to the analysis.
  const removeAnalysis = useCallback(
    async (id) => {
      await deleteAnalysis(id);
      if (id === analysisId) newAnalysis();
      refreshAnalyses();
    },
    [analysisId, newAnalysis, refreshAnalyses],
  );

  // Picking another dataset while an analysis is open starts a new analysis about it.
  const pickDataset = useCallback(
    (id) => {
      if (analysisId && id !== dataset?.id) openAnalysis(null);
      selectDataset(id);
      setSideOpen(false);
    },
    [analysisId, dataset, openAnalysis, selectDataset],
  );

  const loading = analysisId && !runId;
  return (
    <div className="app">
      <Sidebar
        analyses={analyses}
        activeId={analysisId}
        health={health}
        datasets={datasets?.items ?? []}
        dataset={dataset}
        onPickDataset={pickDataset}
        open={sideOpen}
        onClose={() => setSideOpen(false)}
        onSelect={openAnalysis}
        onNew={() => newAnalysis()}
        onDelete={removeAnalysis}
      />
      {sideOpen && <button type="button" className="scrim" aria-label="Close menu" onClick={() => setSideOpen(false)} />}

      <main className="main">
        <Header
          title={analysisId ? analysis?.title || 'Loading…' : 'New analysis'}
          theme={theme}
          onTheme={setTheme}
          onMenu={() => setSideOpen(true)}
        />
        {!analysisId && (
          <NewAnalysis
            value={draft}
            onChange={setDraft}
            onSubmit={start}
            sending={sending}
            error={sendError}
            needsCode={needsCode}
            onUnlock={unlock}
            datasets={datasets?.items ?? []}
            dataset={dataset}
            onPickDataset={pickDataset}
            loadError={loadError}
          />
        )}
        {loading && (
          <div className="main-scroll">
            <div className="main-col">
              {loadError ? <Notice tone="bad">{loadError}</Notice> : <p className="muted">Loading the analysis…</p>}
            </div>
          </div>
        )}
        {analysisId && runId && (
          <AnalysisView
            analysis={analysis}
            runId={runId}
            onPickRun={setPickedRunId}
            state={state}
            workflow={workflow}
            stream={stream}
            replaying={replay.replaying}
            dataset={datasets?.items.find((d) => d.id === analysis?.dataset) ?? dataset}
            onReplay={replay.start}
            onStopReplay={replay.stop}
            onFollowUp={newAnalysis}
          />
        )}
      </main>
    </div>
  );
}
