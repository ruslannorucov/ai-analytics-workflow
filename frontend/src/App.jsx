import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { createRun, getHealth, getWorkflow, listRuns } from './api/client';
import { useRunStream } from './api/useRunStream';
import Composer from './components/Composer';
import Conversation from './components/Conversation';
import DetailPanel from './components/DetailPanel';
import Header from './components/Header';
import Sidebar from './components/Sidebar';
import { buildRunState, isFinished } from './state/runState';
import { useReplay } from './state/useReplay';
import { useTheme } from './state/useTheme';

const DESKTOP = '(min-width: 901px)';
const runIdFromHash = () => new URLSearchParams(window.location.hash.slice(1)).get('run');

export default function App() {
  const [theme, setTheme] = useTheme();
  const [workflow, setWorkflow] = useState(null);
  const [health, setHealth] = useState(null);
  const [runs, setRuns] = useState([]);
  const [runId, setRunId] = useState(runIdFromHash);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [sideOpen, setSideOpen] = useState(false); // phone/tablet only: the sidebar as a drawer
  const [panelOpen, setPanelOpen] = useState(() => window.matchMedia(DESKTOP).matches);
  const [tab, setTab] = useState(null); // null = automatic: Workflow while running, Report when done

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
    refreshRuns();
  }, [refreshRuns]);

  const stream = useRunStream(runId);
  const replay = useReplay(stream.events, runId);
  const events = replay.replaying ? stream.events.slice(0, replay.visibleCount) : stream.events;
  const state = useMemo(() => buildRunState(stream.run, events), [stream.run, events]);
  const finished = isFinished(state);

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
      const run = await createRun(question);
      setDraft('');
      openRun(run.id);
      if (window.matchMedia(DESKTOP).matches) setPanelOpen(true); // watch the agents work
      refreshRuns();
    } catch (err) {
      setSendError(err.message);
    } finally {
      setSending(false);
    }
  }, [draft, sending, openRun, refreshRuns]);

  const showPanel = useCallback((name) => {
    setTab(name);
    setPanelOpen(true);
  }, []);

  const activeTab = tab ?? (finished ? 'report' : 'workflow');

  return (
    <div className="app">
      <Sidebar
        runs={runs}
        activeRunId={runId}
        health={health}
        open={sideOpen}
        onClose={() => setSideOpen(false)}
        onSelect={openRun}
        onNew={newQuestion}
      />
      {sideOpen && <button type="button" className="scrim" aria-label="Close menu" onClick={() => setSideOpen(false)} />}

      <main className="chat">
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
          onShowPanel={showPanel}
          onReplay={() => {
            setTab(null); // automatic tabs: Workflow during the replay, Report at its end
            replay.start();
          }}
          onStopReplay={replay.stop}
          onSuggest={setDraft}
        />
        <Composer value={draft} onChange={setDraft} onSubmit={ask} sending={sending} error={sendError} />
      </main>

      {runId && panelOpen && (
        <DetailPanel
          tab={activeTab}
          onTab={setTab}
          onClose={() => setPanelOpen(false)}
          state={state}
          workflow={workflow}
          replaying={replay.replaying}
        />
      )}
    </div>
  );
}
