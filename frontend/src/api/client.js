// The only module that knows the backend's URLs. Components call these functions
// and never build URLs or parse HTTP errors themselves.

const BASE = import.meta.env.VITE_API_BASE_URL ?? '/api';

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
  }
}

// Public demo: the owner's access code, kept in this browser only (see DEMO_ACCESS_CODE).
const ACCESS_CODE_KEY = 'accessCode';

export function getAccessCode() {
  try {
    return window.localStorage.getItem(ACCESS_CODE_KEY) ?? '';
  } catch {
    return ''; // no storage (private mode, tests)
  }
}

/** Browsers send only plain ASCII in a header: a letter like ə or ş would fail as "not reachable". */
export const isValidAccessCode = (code) => /^[\x21-\x7E]+$/.test(code);

export function setAccessCode(code) {
  try {
    if (code) window.localStorage.setItem(ACCESS_CODE_KEY, code);
    else window.localStorage.removeItem(ACCESS_CODE_KEY);
  } catch {
    // no storage: the code works for this page only
  }
}

async function request(path, options = {}) {
  const code = getAccessCode();
  let response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        ...(code ? { 'X-Access-Code': code } : {}),
        ...options.headers,
      },
    });
  } catch {
    throw new ApiError(0, 'The server is not reachable. Is the backend running?');
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    // FastAPI errors always have the shape {"detail": "..."} (a list for validation errors).
    const detail = body?.detail;
    const message = Array.isArray(detail) ? detail.map((d) => d.msg).join('; ') : detail;
    throw new ApiError(response.status, message || `Request failed (${response.status}).`);
  }
  return body;
}

export const getWorkflow = () => request('/workflow');
export const getRun = (runId) => request(`/runs/${runId}`);
/** The datasets a question can be asked about: { default, items: [{ id, name, description, sample_questions, ... }] }. */
export const listDatasets = () => request('/datasets');

/** Analyses, most recently active first, each with run_count and the status of its main result. */
export const listAnalyses = (limit = 50) => request(`/analyses?limit=${limit}`);
/** One analysis with all its runs (runs, oldest first). */
export const getAnalysis = (analysisId) => request(`/analyses/${analysisId}`);
/** Start an analysis: the server records it with its first run and starts that run (returned as run). */
export const createAnalysis = (brief, dataset) =>
  request('/analyses', { method: 'POST', body: JSON.stringify(dataset ? { brief, dataset } : { brief }) });
/** Give an analysis another name. */
export const renameAnalysis = (analysisId, title) =>
  request(`/analyses/${analysisId}`, { method: 'PATCH', body: JSON.stringify({ title }) });
/** Change the brief and plan again: returns the new run (earlier runs stay). */
export const changeBrief = (analysisId, brief) =>
  request(`/analyses/${analysisId}/brief`, { method: 'PUT', body: JSON.stringify({ brief }) });
/** Remove a finished analysis and its runs from the history (hidden on the server, still counts toward the budget). */
export const deleteAnalysis = (analysisId) => request(`/analyses/${analysisId}`, { method: 'DELETE' });

/** The chat of an analysis: { items: [messages, oldest first] }. */
export const listMessages = (analysisId) => request(`/analyses/${analysisId}/messages`);
/** Ask the analyst: returns { items: [your question, the answer] }, both recorded. */
/** runId: the result tab open on screen (what "this chart" means). */
/** editOf: the id of your newest question, which this text replaces. */
export const sendMessage = (analysisId, text, runId = null, editOf = null) =>
  request(`/analyses/${analysisId}/messages`, {
    method: 'POST',
    body: JSON.stringify({ text, run_id: runId, edit_of: editOf }),
  });
/** Answer the question behind an error message again (the question is not recorded twice). */
export const retryMessage = (analysisId, messageId, runId = null) =>
  request(`/analyses/${analysisId}/messages/${messageId}/retry`, { method: 'POST', body: JSON.stringify({ run_id: runId }) });
/** The "Calculate" button of an offer: starts the offered calculation. */
export const acceptOffer = (analysisId, messageId) =>
  request(`/analyses/${analysisId}/messages/${messageId}/accept`, { method: 'POST' });
/** The newest final report of an analysis (404: never combined). */
export const getFinalReport = (analysisId) => request(`/analyses/${analysisId}/final-report`);
/** The "Combine results" button: a new version of the final report; returns chat messages. */
export const combineResults = (analysisId) => request(`/analyses/${analysisId}/final-report`, { method: 'POST' });

/** The dashboards by name: { items: [{ id, title, dataset_name, latest_day, updated_at, ... }] }. */
export const listDashboards = () => request('/dashboards');
/** One day of a dashboard with all its numbers (day null: the latest day with data). */
export const getDashboard = (id, day = null) => request(`/dashboards/${encodeURIComponent(id)}${day ? `?day=${day}` : ''}`);

const dashboardMessages = (id, day, rest = '') => `/dashboards/${encodeURIComponent(id)}/messages${rest}?day=${day}`;
/** The chat of one day of a dashboard: { items: [messages, oldest first] }. */
export const listDashboardMessages = (id, day) => request(dashboardMessages(id, day));
/** Ask about that day. scope: the branch chosen on screen; editOf: as in sendMessage. */
export const sendDashboardMessage = (id, day, text, scope = null, editOf = null) =>
  request(dashboardMessages(id, day), { method: 'POST', body: JSON.stringify({ text, scope, edit_of: editOf }) });
/** Answer the question behind an error message again. */
export const retryDashboardMessage = (id, day, messageId, scope = null) =>
  request(dashboardMessages(id, day, `/${messageId}/retry`), { method: 'POST', body: JSON.stringify({ scope }) });
/** The "Start new analysis" button of an offer: the answer's details.analysis_id is the new analysis. */
export const acceptDashboardOffer = (id, day, messageId) =>
  request(dashboardMessages(id, day, `/${messageId}/accept`), { method: 'POST' });

/** Uploaded Excel/CSV files, newest first: { items: [{ id, name, filename, profile, ... }] }. */
export const listUploads = () => request('/uploads');
/**
 * Upload an Excel or CSV file: the body is the file itself (no form). The server masks its
 * personal data and stores its sheets as tables; returns the upload with its profile.
 */
export const uploadFile = (file) =>
  request(`/uploads?filename=${encodeURIComponent(file.name)}`, {
    method: 'POST',
    body: file,
    headers: { 'Content-Type': 'application/octet-stream' },
  });
/** Remove an uploaded file from the list (analyses about it keep their results). */
export const deleteUpload = (uploadId) => request(`/uploads/${uploadId}`, { method: 'DELETE' });

/** Answer the plan or SQL approval a run waits for. */
export const sendApproval = (runId, approved, feedback) =>
  request(`/runs/${runId}/approval`, {
    method: 'POST',
    body: JSON.stringify(approved ? { approved: true } : { approved: false, feedback: feedback || null }),
  });

/** Stop a run: a queued or waiting run ends at once, a working one when its current step lets go. */
export const cancelRun = (runId) => request(`/runs/${runId}/cancel`, { method: 'POST' });
/** Run an ended run again (or from the step that did not finish): returns the new run of the same analysis. */
export const retryRun = (runId, fromFailedStep = false) =>
  request(`/runs/${runId}/retry`, { method: 'POST', body: JSON.stringify({ from_failed_step: fromFailedStep }) });

/** The charts a run's report shows: { charts, original (the agents' charts), version (0: not edited) }. */
export const getReportCharts = (runId) => request(`/runs/${runId}/report/charts`);
/** Save edited charts as a new version; 409 when the report changed since baseVersion, 422 when one cannot be drawn. */
export const saveReportCharts = (runId, charts, baseVersion) =>
  request(`/runs/${runId}/report/charts`, {
    method: 'PUT',
    body: JSON.stringify({ charts, base_version: baseVersion, source: 'panel' }),
  });
/** Back to the version before the newest edit. */
export const undoReportCharts = (runId) => request(`/runs/${runId}/report/charts/undo`, { method: 'POST' });
/** Back to the charts the agents made. */
export const resetReportCharts = (runId) => request(`/runs/${runId}/report/charts`, { method: 'DELETE' });

/** URL of the run's report as a PDF file (a plain link: the browser downloads it). */
/** A report as a file to download: format pdf, pptx (PowerPoint) or xlsx (Excel). */
export const reportFileUrl = (runId, format) => `${BASE}/runs/${runId}/report.${format}`;
/** The newest final report of an analysis as a file. */
export const finalReportFileUrl = (analysisId, format) => `${BASE}/analyses/${analysisId}/final-report.${format}`;

/** URL of the run's live event stream (Server-Sent Events). */
export const runEventsUrl = (runId) => `${BASE}/runs/${runId}/events`;
/** GET /health answers 503 with the same body when a database is down; both are an answer here. */
export const getHealth = () =>
  request('/health').catch((err) => ({ status: 'degraded', checks: {}, detail: err.message }));
