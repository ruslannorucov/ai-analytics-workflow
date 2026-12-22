import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  cancelRun,
  changeBrief,
  createAnalysis,
  deleteAnalysis,
  deleteUpload,
  getAccessCode,
  getAnalysis,
  getHealth,
  getRun,
  getWorkflow,
  isValidAccessCode,
  listAnalyses,
  listDashboards,
  listDatasets,
  listUploads,
  renameAnalysis,
  retryRun,
  setAccessCode,
  uploadFile,
} from './api/client';
import { useRunStream } from './api/useRunStream';
import AnalysisView from './components/AnalysisView';
import ChatLauncher from './components/ChatLauncher';
import ChatPanel from './components/ChatPanel';
import DashboardPage from './components/DashboardPage';
import Header from './components/Header';
import NewAnalysis from './components/NewAnalysis';
import { Notice } from './components/Notice';
import Sidebar from './components/Sidebar';
import { FINAL_TAB, invitationSeen, invitationText, isAnalysisBusy, markInvitationSeen } from './state/chat';
import { analysisHash, dashboardHash, parseHash } from './state/location';
import { buildRunState, FINAL_RUN_STATUSES, insightReport } from './state/runState';
import { useAnalysisChat } from './state/useAnalysisChat';
import { useDataset } from './state/useDataset';
import { useTheme } from './state/useTheme';
import { checkFile, uploadAsDataset } from './state/uploads';
import { isFileDataset, workflowFor } from './state/workflow';

/**
 * The whole screen: analyses on the left, the open analysis (or a new one) in the middle,
 * its chat on the right when opened with the robot button at the bottom right.
 * An open dashboard has the screen for itself: the left column waits behind the menu button.
 * Data sources are the server's datasets and the Excel/CSV files uploaded here.
 */
export default function App() {
  const [theme, setTheme] = useTheme();
  const [workflow, setWorkflow] = useState(null);
  const [health, setHealth] = useState(null);
  const [serverDatasets, setServerDatasets] = useState(null); // { default, items } from GET /datasets
  const [uploads, setUploads] = useState([]); // GET /uploads: uploaded files, newest first
  const [uploading, setUploading] = useState(null); // the name of the file being uploaded
  const [uploadError, setUploadError] = useState(null);
  const pendingUpload = useRef(null); // a file that waits for the access code
  // Databases first, then uploaded files: both are datasets of an analysis.
  const datasets = useMemo(
    () => serverDatasets && { ...serverDatasets, items: [...serverDatasets.items, ...uploads.map(uploadAsDataset)] },
    [serverDatasets, uploads],
  );
  const [dataset, selectDataset] = useDataset(datasets); // the dataset of the next analysis
  const [analyses, setAnalyses] = useState([]);
  const [analysisId, setAnalysisId] = useState(() => parseHash(window.location.hash).analysis);
  const [dashboards, setDashboards] = useState([]); // GET /dashboards
  const [dashboard, setDashboard] = useState(() => parseHash(window.location.hash).dashboard); // { id, day } or null
  const [analysis, setAnalysis] = useState(null); // GET /analyses/{id}: the analysis with its runs
  const [pickedRunId, setPickedRunId] = useState(null); // null = the latest run of the analysis
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState(null);
  const [needsCode, setNeedsCode] = useState(false); // public demo: the server asked for an access code
  const [loadError, setLoadError] = useState(null);
  const [sideOpen, setSideOpen] = useState(false); // phone/tablet only: the sidebar as a drawer
  const [chatOpen, setChatOpen] = useState(false);
  const [wiggle, setWiggle] = useState(0); // counts finished runs: the robot shakes each time
  const [invite, setInvite] = useState(null); // { analysisId, text }: the bubble above the robot

  // -- data ---------------------------------------------------------------------------------
  const refreshAnalyses = useCallback(() => {
    listAnalyses()
      .then((page) => {
        setAnalyses(page.items);
        setLoadError(null);
      })
      .catch((err) => setLoadError(err.message));
  }, []);

  const refreshDashboards = useCallback(() => {
    listDashboards()
      .then((page) => setDashboards(page.items))
      .catch(() => {}); // the analyses work without them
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
    listDatasets().then(setServerDatasets).catch((err) => setLoadError(err.message));
    listUploads()
      .then((page) => setUploads(page.items))
      .catch(() => setUploads([])); // a server without uploads still offers its databases
    refreshAnalyses();
    refreshDashboards();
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
  }, [refreshAnalyses, refreshDashboards]);

  useEffect(() => {
    setAnalysis((current) => (current?.id === analysisId ? current : null));
    refreshAnalysis(analysisId);
  }, [analysisId, refreshAnalysis]);

  const runs = analysis?.id === analysisId ? analysis.runs : [];
  const runId = (runs.some((r) => r.id === pickedRunId) ? pickedRunId : runs.at(-1)?.id) ?? null;
  const finalOpen = pickedRunId === FINAL_TAB && runs.length > 0; // the final report instead of a run

  const stream = useRunStream(runId);
  const state = useMemo(() => buildRunState(stream.run, stream.events), [stream.run, stream.events]);

  // -- chat -----------------------------------------------------------------------------------
  const chat = useAnalysisChat(analysisId);
  const busy = isAnalysisBusy(runs);
  const report = insightReport(state);

  // A run that finishes while you watch (not one opened after it ended):
  // the robot shakes, and the first time in an analysis it invites you to ask.
  const greeted = useRef(new Set());
  const liveFinish =
    Boolean(report) && stream.run?.id === runId && !FINAL_RUN_STATUSES.has(stream.run.status);
  useEffect(() => {
    if (!liveFinish || greeted.current.has(runId)) return;
    greeted.current.add(runId);
    setWiggle((n) => n + 1);
    if (!invitationSeen(analysisId)) {
      markInvitationSeen(analysisId);
      setInvite({ analysisId, text: invitationText(report) });
    }
  }, [liveFinish, runId, analysisId, report]);

  // When a calculation from the chat ends, its result is in the chat: read it again.
  const { reload: reloadChat } = chat;
  const wasBusy = useRef(false);
  useEffect(() => {
    if (wasBusy.current && !busy) reloadChat();
    wasBusy.current = busy;
  }, [busy, reloadChat]);

  const openChat = useCallback(() => {
    setChatOpen(true);
    setInvite(null);
  }, []);

  // A calculation from the chat is the newest run: show it in the middle, where its SQL waits
  // for approval (on a phone the chat covers the screen, so it steps aside).
  // A chart the chat changed: show that report, where the change is. A final report: show it.
  const { send: sendToChat, accept: acceptInChat, combine: combineInChat, retry: retryInChat, resend: resendInChat, unlock: unlockChatCode } = chat;
  const afterAnswer = useCallback(
    (answer) => {
      if (answer?.kind === 'final_report') {
        setPickedRunId(FINAL_TAB);
        return;
      }
      if (answer?.kind === 'chart_edit' && answer.run_id && answer.details?.version != null) {
        setPickedRunId(answer.run_id);
        return;
      }
      if (answer?.kind !== 'calculation') return;
      setPickedRunId(null);
      refreshAnalysis(analysisId);
      refreshAnalyses();
      if (window.matchMedia('(max-width: 900px)').matches) setChatOpen(false);
    },
    [analysisId, refreshAnalysis, refreshAnalyses],
  );

  const askAnalyst = useCallback(
    async (text, editOf = null) => {
      openChat();
      afterAnswer(await sendToChat(text, { runId: finalOpen ? null : runId, editOf }));
    },
    [openChat, sendToChat, afterAnswer, runId, finalOpen],
  );

  // The button answers in the chat too (and asks for the access code there).
  const combineResults = useCallback(async () => {
    openChat();
    afterAnswer(await combineInChat());
  }, [openChat, combineInChat, afterAnswer]);

  const acceptOffer = useCallback(async (offer) => afterAnswer(await acceptInChat(offer)), [acceptInChat, afterAnswer]);

  const unlockChat = useCallback(async (code) => afterAnswer(await unlockChatCode(code)), [unlockChatCode, afterAnswer]);

  const retryMessage = useCallback(
    async (message) => afterAnswer(await retryInChat(message, finalOpen ? null : runId)),
    [retryInChat, afterAnswer, runId, finalOpen],
  );
  const resend = useCallback(async () => afterAnswer(await resendInChat()), [resendInChat, afterAnswer]);

  // -- stop and run again ---------------------------------------------------------------------
  // The stopped run is shown while it ends: its events say when that is.
  const stopRun = useCallback(
    async (id) => {
      await cancelRun(id);
      setPickedRunId(id);
      refreshAnalysis(analysisId);
    },
    [analysisId, refreshAnalysis],
  );
  // A new run of the same analysis: the newest one, so it is what the middle shows.
  const showNewRun = useCallback(() => {
    setPickedRunId(null);
    refreshAnalysis(analysisId);
    refreshAnalyses();
    reloadChat();
  }, [analysisId, refreshAnalysis, refreshAnalyses, reloadChat]);
  const runAgain = useCallback(
    async (id, { fromFailedStep = false } = {}) => {
      await retryRun(id, fromFailedStep);
      showNewRun();
    },
    [showNewRun],
  );
  const planAgain = useCallback(
    async (brief) => {
      await changeBrief(analysisId, brief);
      showNewRun();
    },
    [analysisId, showNewRun],
  );
  const rename = useCallback(
    async (title) => {
      const renamed = await renameAnalysis(analysisId, title);
      setAnalysis((current) => (current?.id === renamed.id ? { ...current, ...renamed } : current));
      refreshAnalyses();
    },
    [analysisId, refreshAnalyses],
  );

  const showRun = useCallback((id) => {
    setPickedRunId(id);
    if (window.matchMedia('(max-width: 900px)').matches) setChatOpen(false);
  }, []);

  // An opened analysis brings its dataset along: the next analysis starts on the same data.
  const analysisDataset = analysis?.id === analysisId ? analysis?.dataset : null;
  useEffect(() => {
    if (analysisDataset) selectDataset(analysisDataset);
  }, [analysisDataset, selectDataset]);

  // Keep the list and the open analysis in step with the run's status.
  useEffect(() => {
    if (!analysisId) return;
    refreshAnalyses();
    refreshAnalysis(analysisId);
  }, [analysisId, state.status, refreshAnalyses, refreshAnalysis]);

  // The URL remembers the open analysis or dashboard, so a refresh or a shared link reopens it.
  useEffect(() => {
    const target = dashboard ? dashboardHash(dashboard) : analysisHash(analysisId);
    if (window.location.hash !== target) window.history.replaceState(null, '', target || ' ');
  }, [analysisId, dashboard]);

  // -- actions ------------------------------------------------------------------------------
  const openAnalysis = useCallback((id) => {
    setDashboard(null);
    setAnalysisId(id);
    setPickedRunId(null);
    setSideOpen(false);
    setSendError(null);
    setLoadError(null);
  }, []);

  const openDashboard = useCallback((id, day = null) => {
    openAnalysis(null);
    setDashboard({ id, day });
  }, [openAnalysis]);
  const openDashboardDay = useCallback((day) => setDashboard((now) => now && { ...now, day }), []);

  const newAnalysis = useCallback(
    (brief = '') => {
      openAnalysis(null);
      setDraft(brief);
      setChatOpen(false);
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
            : 'Starting an analysis on this demo needs an access code. You can still open the analyses in the list.',
        );
      } else {
        setSendError(err.message);
      }
    } finally {
      setSending(false);
    }
  }, [draft, sending, dataset, openAnalysis, refreshAnalyses]);

  // The access code is saved in this browser, then the analysis is started again.
  // -- uploaded files ---------------------------------------------------------------------
  // The file is read, masked and stored by the server; then it is the data of the next analysis.
  const upload = useCallback(
    async (file) => {
      openAnalysis(null);
      setSideOpen(false);
      setUploadError(null);
      const problem = checkFile(file);
      if (problem) {
        setUploadError(problem);
        return;
      }
      setUploading(file.name);
      try {
        const created = await uploadFile(file);
        pendingUpload.current = null;
        setUploads((items) => [created, ...items.filter((u) => u.id !== created.id)]);
        selectDataset(created.id);
      } catch (err) {
        if (err.status === 401) {
          const hadCode = Boolean(getAccessCode());
          setAccessCode('');
          pendingUpload.current = file;
          setNeedsCode(true);
          setUploadError(
            hadCode ? 'That access code is not right.' : 'Uploading a file on this demo needs an access code. Enter it below.',
          );
        } else {
          setUploadError(err.message);
        }
      } finally {
        setUploading(null);
      }
    },
    [openAnalysis, selectDataset],
  );

  const removeUpload = useCallback(
    async (id) => {
      await deleteUpload(id);
      setUploads((items) => items.filter((u) => u.id !== id));
      if (dataset?.id === id) selectDataset(serverDatasets?.default ?? '');
    },
    [dataset, selectDataset, serverDatasets],
  );

  // The access code is saved in this browser, then the upload or the analysis is tried again.
  const unlock = useCallback(
    (code) => {
      if (!isValidAccessCode(code)) {
        setSendError('Access codes use only Latin letters, digits and symbols, without spaces.');
        return;
      }
      setAccessCode(code);
      setNeedsCode(false);
      setSendError(null);
      if (pendingUpload.current) upload(pendingUpload.current);
      else start();
    },
    [start, upload],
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
      if (dashboard || (analysisId && id !== dataset?.id)) openAnalysis(null);
      selectDataset(id);
      setSideOpen(false);
    },
    [analysisId, dashboard, dataset, openAnalysis, selectDataset],
  );

  const loading = analysisId && !runId;
  // The open analysis sees its own data: a database run shows no Excel Agent, a file run starts with it.
  const runWorkflow = useMemo(() => workflowFor(workflow, analysis?.dataset), [workflow, analysis?.dataset]);
  const analysisDatasetInfo =
    datasets?.items.find((d) => d.id === analysis?.dataset) ??
    (isFileDataset(analysis?.dataset) ? { id: analysis.dataset, name: 'Removed file', kind: 'file' } : dataset);
  return (
    <div className={`app ${dashboard ? 'is-focused' : ''}`}>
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
        uploading={uploading}
        onUpload={upload}
        dashboards={dashboards}
        activeDashboard={dashboard?.id}
        onOpenDashboard={openDashboard}
      />
      {sideOpen && <button type="button" className="scrim" aria-label="Close menu" onClick={() => setSideOpen(false)} />}

      {dashboard ? (
        <DashboardPage
          key={dashboard.id}
          open={dashboard}
          title={dashboards.find((d) => d.id === dashboard.id)?.title ?? 'Dashboard'}
          theme={theme}
          onTheme={setTheme}
          onMenu={() => setSideOpen(true)}
          onDay={openDashboardDay}
          onAnalysis={openAnalysis}
          onLoaded={refreshDashboards}
        />
      ) : (
        <main className="main">
          <Header
            title={analysisId ? analysis?.title || 'Loading…' : 'New analysis'}
            theme={theme}
            onTheme={setTheme}
            onMenu={() => setSideOpen(true)}
            onRename={analysis?.id === analysisId && analysisId ? rename : null}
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
              uploading={uploading}
              uploadError={uploadError}
              onUpload={upload}
              onRemoveUpload={removeUpload}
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
              finalOpen={finalOpen}
              onCombine={busy ? null : combineResults}
              state={state}
              workflow={runWorkflow}
              stream={stream}
              dataset={analysisDatasetInfo}
              onFollowUp={askAnalyst}
              messages={chat.messages}
              onOpenChat={chatOpen ? null : openChat}
              onStop={stopRun}
              onRunAgain={busy ? null : runAgain}
              onChangeBrief={busy ? null : planAgain}
              dashboards={dashboards}
              onOpenDashboard={openDashboard}
            />
          )}
          {analysisId && !chatOpen && (
            <ChatLauncher
              wiggle={wiggle}
              invitation={invite?.analysisId === analysisId ? invite.text : null}
              onOpen={openChat}
              onDismiss={() => setInvite(null)}
            />
          )}
        </main>
      )}
      {analysisId && chatOpen && (
        <ChatPanel
          key={analysisId}
          chat={chat}
          runs={runs}
          shownRunId={finalOpen ? null : runId}
          busy={busy}
          invitation={invitationText(report)}
          suggestions={report?.follow_up_questions ?? []}
          onSend={askAnalyst}
          onUnlock={unlockChat}
          onAccept={acceptOffer}
          onRetry={retryMessage}
          onResend={resend}
          onStop={stopRun}
          onRunAgain={runAgain}
          onShowRun={showRun}
          onNewAnalysis={newAnalysis}
          onClose={() => setChatOpen(false)}
        />
      )}
    </div>
  );
}
