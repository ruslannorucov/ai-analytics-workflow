import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  createRun,
  deleteRun,
  getAccessCode,
  getHealth,
  getWorkflow,
  listDatasets,
  listRuns,
  setAccessCode,
} from './api/client';
import { useRunStream } from './api/useRunStream';
import Composer from './components/Composer';
import Conversation from './components/Conversation';
import DetailPanel from './components/DetailPanel';
import Header from './components/Header';
import Sidebar from './components/Sidebar';
import { buildRunState, isFinished } from './state/runState';
import { useDataset } from './state/useDataset';
import { useReplay } from './state/useReplay';
import { CHAT_MIN_WIDTH, usePanelWidth } from './state/usePanelWidth';
import { useTheme } from './state/useTheme';

const DESKTOP = '(min-width: 901px)';
const runIdFromHash = () => new URLSearchParams(window.location.hash.slice(1)).get('run');

export default function App() {
  const [theme, setTheme] = useTheme();
  const [workflow, setWorkflow] = useState(null);
  const [health, setHealth] = useState(null);
  const [datasets, setDatasets] = useState(null); // { default, items } from GET /datasets
  const [dataset, selectDataset] = useDataset(datasets); // the dataset new questions go to
  const [runs, setRuns] = useState([]);
  const [runId, setRunId] = useState(runIdFromHash);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState(null);
  const [needsCode, setNeedsCode] = useState(false); // public demo: the server asked for an access code
  const [loadError, setLoadError] = useState(null);
  const [sideOpen, setSideOpen] = useState(false); // phone/tablet only: the sidebar as a drawer
  const [panelOpen, setPanelOpen] = useState(() => window.matchMedia(DESKTOP).matches);
  const [tab, setTab] = useState(null); // null = automatic: Workflow while running, Report when done
  const [panelWidth, setPanelWidth] = usePanelWidth();
  const chatRef = useRef(null);

  // -- data ---------------------------------------------------------------------------------
  const refreshRuns = useCallback(() => {
    listRuns()
      .then((page) => {
        setRuns(page.items);
        setLoadError(null);
      })
      .catch((err) => setLoadError(err.message));
  }, []);

  useEffect(() => {
    getWorkflow().then(setWorkflow).catch((err) => setLoadError(err.message));
    getHealth().then(setHealth).catch(() => setHealth(null));
    listDatasets().then(setDatasets).catch((err) => setLoadError(err.message));
    refreshRuns();
  }, [refreshRuns]);

  const stream = useRunStream(runId);
  const replay = useReplay(stream.events, runId);
  const events = replay.replaying ? stream.events.slice(0, replay.visibleCount) : stream.events;
  const state = useMemo(() => buildRunState(stream.run, events), [stream.run, events]);
  const finished = isFinished(state);

  // An opened run brings its dataset along, so a follow-up question asks about the same data.
  const runDataset = stream.run?.id === runId ? stream.run?.dataset : null;
  useEffect(() => {
    if (runDataset) selectDataset(runDataset);
  }, [runDataset, selectDataset]);

  // Keep the history list in step with the open run's status.
  useEffect(() => {
    if (runId && !replay.replaying) refreshRuns();
  }, [runId, state.status, replay.replaying, refreshRuns]);

  // When the open run finishes, the panel moves on to the Report by itself.
  const wasFinished = useRef(finished);
  useEffect(() => {
    if (finished && !wasFinished.current) setTab(null);
    wasFinished.current = finished;
  }, [finished]);

  // The URL remembers the open run (#run=<id>), so a refresh or a shared link reopens it.
  useEffect(() => {
    const target = runId ? `#run=${runId}` : ' ';
    if (window.location.hash !== target.trim()) window.history.replaceState(null, '', target);
  }, [runId]);

  // -- actions ------------------------------------------------------------------------------
  const openRun = useCallback((id) => {
    setRunId(id);
    setTab(null);
    setSideOpen(false);
    setSendError(null);
  }, []);

  const newQuestion = useCallback(() => {
    openRun(null);
    setDraft('');
  }, [openRun]);

  const ask = useCallback(async () => {
    const question = draft.trim();
    if (!question || sending) return;
    setSending(true);
    setSendError(null);
    try {
      const run = await createRun(question, dataset?.id);
      setDraft('');
      openRun(run.id);
      if (window.matchMedia(DESKTOP).matches) setPanelOpen(true); // watch the agents work
      refreshRuns();
    } catch (err) {
      if (err.status === 401) {
        const hadCode = Boolean(getAccessCode());
        setAccessCode('');
        setNeedsCode(true);
        setSendError(
          hadCode
            ? 'That access code is not right.'
            : 'Asking questions on this demo needs an access code. You can still open and replay the runs in the list.',
        );
      } else {
        setSendError(err.message);
      }
    } finally {
      setSending(false);
    }
  }, [draft, sending, dataset, openRun, refreshRuns]);

  // The access code is saved in this browser, then the question is sent again.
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
      ask();
    },
    [ask],
  );

  // Errors are shown by the sidebar, next to the run.
  const removeRun = useCallback(
    async (id) => {
      await deleteRun(id);
      if (id === runId) newQuestion();
      refreshRuns();
    },
    [runId, newQuestion, refreshRuns],
  );

  // Picking another dataset while a run is open starts a new question about it.
  const pickDataset = useCallback(
    (id) => {
      if (runId && id !== dataset?.id) openRun(null);
      selectDataset(id);
      setSideOpen(false);
    },
    [runId, dataset, openRun, selectDataset],
  );

  const showPanel = useCallback((name) => {
    setTab(name);
    setPanelOpen(true);
  }, []);

  const activeTab = tab ?? (finished ? 'report' : 'workflow');

  // The panel may take the space the chat can spare: the chat keeps at least CHAT_MIN_WIDTH.
  const maxPanelWidth = useCallback(
    (current) => current + (chatRef.current?.offsetWidth ?? 0) - CHAT_MIN_WIDTH,
    [],
  );

  return (
    <div className="app">
      <Sidebar
        runs={runs}
        activeRunId={runId}
        health={health}
        datasets={datasets?.items ?? []}
        dataset={dataset}
        onPickDataset={pickDataset}
        open={sideOpen}
        onClose={() => setSideOpen(false)}
        onSelect={openRun}
        onNew={newQuestion}
        onDelete={removeRun}
      />
      {sideOpen && <button type="button" className="scrim" aria-label="Close menu" onClick={() => setSideOpen(false)} />}

      <main className="chat" ref={chatRef}>
        <Header
          title={runId ? state.question || 'Loading…' : 'New question'}
          theme={theme}
          onTheme={setTheme}
          onMenu={() => setSideOpen(true)}
          panelOpen={panelOpen}
          onTogglePanel={() => setPanelOpen((open) => !open)}
          showPanelToggle={Boolean(runId)}
        />
        <Conversation
          runId={runId}
          state={state}
          workflow={workflow}
          stream={stream}
          replaying={replay.replaying}
          loadError={loadError}
          dataset={dataset}
          onShowPanel={showPanel}
          onReplay={() => {
            setTab(null); // automatic tabs: Workflow during the replay, Report at its end
            replay.start();
          }}
          onStopReplay={replay.stop}
          onSuggest={setDraft}
        />
        <Composer
          value={draft}
          onChange={setDraft}
          onSubmit={ask}
          sending={sending}
          error={sendError}
          needsCode={needsCode}
          onUnlock={unlock}
          dataset={dataset}
        />
      </main>

      {runId && panelOpen && (
        <DetailPanel
          tab={activeTab}
          onTab={setTab}
          onClose={() => setPanelOpen(false)}
          state={state}
          workflow={workflow}
          dataset={dataset}
          replaying={replay.replaying}
          width={panelWidth}
          onResize={setPanelWidth}
          getMaxWidth={maxPanelWidth}
        />
      )}
    </div>
  );
}
