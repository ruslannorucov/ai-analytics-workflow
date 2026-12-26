// The only module that knows the backend's URLs. Components call these functions
// and never build URLs or parse HTTP errors themselves.

const BASE = import.meta.env.VITE_API_BASE_URL ?? '/api';

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
  }
}

let accessChanged = () => {};
/** listener(): the server refused a request because of who asks (logged out, another role): ask it again who that is. */
export function onAccessChanged(listener) {
  accessChanged = listener;
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        ...options.headers,
      },
    });
  } catch {
    throw new ApiError(0, 'The server is not reachable. Is the backend running?');
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    if ([401, 403].includes(response.status) && !path.startsWith('/auth/')) accessChanged();
    // FastAPI errors always have the shape {"detail": "..."} (a list for validation errors).
    const detail = body?.detail;
    const message = Array.isArray(detail) ? detail.map((d) => d.msg).join('; ') : detail;
    throw new ApiError(response.status, message || `Request failed (${response.status}).`);
  }
  return body;
}

/** Who is logged in and what they may do: { user, can_view, can_work, can_manage, login, setup }. The cookie is not readable here. */
export const getSession = () => request('/auth/session');
export const logIn = (email, password) => request('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) });
export const logOut = () => request('/auth/logout', { method: 'POST' });
/** The first owner of a new installation: { code, name, email, password }. */
export const setUp = (owner) => request('/auth/setup', { method: 'POST', body: JSON.stringify(owner) });
export const changePassword = (current, password) =>
  request('/auth/password', { method: 'POST', body: JSON.stringify({ current, password }) });
/** Whose one-time link this is: { name, email, invited }; 404: it does not work any more. */
export const checkLink = (token) => request('/auth/link', { method: 'POST', body: JSON.stringify({ token }) });
export const acceptLink = (token, password) =>
  request('/auth/link/accept', { method: 'POST', body: JSON.stringify({ token, password }) });

/** For owners: everybody who has access. */
export const listUsers = () => request('/users');
/** { email, name, role }: returns { user, token }; the token is in the link to send (state/session.js). */
export const inviteUser = (person) => request('/users', { method: 'POST', body: JSON.stringify(person) });
export const updateUser = (id, changes) => request(`/users/${id}`, { method: 'PATCH', body: JSON.stringify(changes) });
/** A new link for a lost invitation or a forgotten password: { user, token }. */
export const newUserLink = (id) => request(`/users/${id}/link`, { method: 'POST' });

export const getWorkflow = () => request('/workflow');
export const getRun = (runId) => request(`/runs/${runId}`);
/** The datasets a question can be asked about: { default, items: [{ id, name, description, sample_questions, ... }] }. */
export const listDatasets = () => request('/datasets');

/** Hidden and undecided personal columns of the databases (owners): { items }. */
export const getPersonalData = () => request('/datasets/personal-data');

/** Analyses, most recently active first, each with run_count and the status of its main result. */
export const listAnalyses = (limit = 50) => request(`/analyses?limit=${limit}`);
/** One analysis with all its runs (runs, oldest first) and the dashboards that show a result of it. */
export const getAnalysis = (analysisId) => request(`/analyses/${analysisId}`);
/**
 * Start an analysis: the server records it with its first run and starts that run (returned as run).
 * dashboardId: the dashboard its results are meant for ("Add chart" > "New analysis").
 */
export const createAnalysis = (brief, dataset, dashboardId = null) =>
  request('/analyses', {
    method: 'POST',
    body: JSON.stringify({ brief, ...(dataset && { dataset }), ...(dashboardId && { dashboard_id: dashboardId }) }),
  });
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

/** The dashboards, the last changed first: { items: [{ id, title, card_count, updated_at }] }. */
export const listDashboards = () => request('/dashboards');
/** One dashboard with its cards in page order. */
export const getDashboard = (id) => request(`/dashboards/${encodeURIComponent(id)}`);
/** A new dashboard, empty or with its first card (chartCard, numberCard in state/dashboard.js). */
export const createDashboard = (title, card = null) =>
  request('/dashboards', { method: 'POST', body: JSON.stringify({ title, card }) });
/** A save of the Edit mode, stored as a whole: { title, cards: [{ id, chart, title, brief }], remove: [ids] }, each optional. */
export const editDashboard = (id, changes) =>
  request(`/dashboards/${id}`, { method: 'PATCH', body: JSON.stringify(changes) });
/** What "Add chart" offers: { items: [a finished run with its charts and numbers], more }, of all analyses or of one. */
export const listResults = (id, analysisId = null) =>
  request(`/dashboards/${id}/results${analysisId ? `?analysis_id=${analysisId}` : ''}`);
/** Remove a dashboard from the list; the analyses behind its cards stay. */
export const deleteDashboard = (id) => request(`/dashboards/${id}`, { method: 'DELETE' });
/** Copy a result of a finished run to a dashboard; returns { id } of the new card. */
export const addDashboardCard = (id, card) =>
  request(`/dashboards/${id}/cards`, { method: 'POST', body: JSON.stringify(card) });
/** The days a result would cover and whether they can move with the data (nothing is added). */
export const getCardPeriod = (card) => request('/dashboards/period', { method: 'POST', body: JSON.stringify(card) });
/** Today's numbers for the cards that are due; force: for all of them now. Returns the dashboard. */
export const refreshDashboard = (id, force = false) =>
  request(`/dashboards/${id}/refresh${force ? '?force=true' : ''}`, { method: 'POST' });
/** Then the short texts about the changed numbers (one AI call): { dashboard, error }. */
export const writeInsights = (id, force = false) =>
  request(`/dashboards/${id}/insights${force ? '?force=true' : ''}`, { method: 'POST' });
/** What a dashboard can be filtered by: { fields: [{ name, label, values, cards }], date_cards, clicks: { cardId: target } }. */
export const getFilterOptions = (id) => request(`/dashboards/${id}/filters`);
/** The dashboard through filters that are not stored. active: { filters, cards, click } as JSON text (state/filters.js). */
export const getFiltered = (id, active) => request(`/dashboards/${id}/filtered`, { method: 'POST', body: active });
/** Keep { filters, cards } for everybody; returns the dashboard with its new numbers. */
export const saveFilters = (id, { filters, cards }) =>
  request(`/dashboards/${id}/filters`, { method: 'PUT', body: JSON.stringify({ filters, cards }) });
export const removeDashboardCard = (id, cardId) => request(`/dashboards/${id}/cards/${cardId}`, { method: 'DELETE' });

/**
 * What a dashboard for this brief would show (one AI call): { status, items, missing, ... }; nothing starts.
 * nameIt: the agent names the dashboard too.
 */
export const planDashboard = (id, brief, nameIt = false) =>
  request(`/dashboards/${id}/plan`, { method: 'POST', body: JSON.stringify({ brief, name_it: nameIt }) });
/** The plan and how far each item is; null: there is none. */
export const getPlan = (id) => request(`/dashboards/${id}/plan`);
/** Yes to these items (ids): what exists is added, the new analyses run one after another. Returns the plan. */
export const buildPlan = (id, items) =>
  request(`/dashboards/${id}/plan/build`, { method: 'POST', body: JSON.stringify({ items }) });
export const retryPlanItem = (id, item) => request(`/dashboards/${id}/plan/items/${item}/retry`, { method: 'POST' });
/** Forget the plan and stop what runs for it; the cards stay. */
export const discardPlan = (id) => request(`/dashboards/${id}/plan`, { method: 'DELETE' });

/** The chat of a dashboard: { items: [messages, oldest first] }. */
export const listDashboardMessages = (id) => request(`/dashboards/${id}/messages`);
/** Ask about a dashboard: returns { items: [your question, the answer] }. editOf: as in sendMessage. filters: those of the page now. */
export const sendDashboardMessage = (id, text, editOf = null, filters = null) =>
  request(`/dashboards/${id}/messages`, { method: 'POST', body: JSON.stringify({ text, edit_of: editOf, filters }) });
export const retryDashboardMessage = (id, messageId, filters = null) =>
  request(`/dashboards/${id}/messages/${messageId}/retry`, { method: 'POST', body: JSON.stringify({ filters }) });
/** The "Start new analysis" button of an offer: the answer's details.analysis_id is the new analysis. */
export const acceptDashboardOffer = (id, messageId) =>
  request(`/dashboards/${id}/messages/${messageId}/accept`, { method: 'POST' });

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

/** The teams and the data sources they can get (owners): { items, datasets }. */
export const listTeams = () => request('/teams');
/** body: { name, datasets: [ids] or null for all }. */
export const createTeam = (body) => request('/teams', { method: 'POST', body: JSON.stringify(body) });
export const updateTeam = (id, body) => request(`/teams/${id}`, { method: 'PUT', body: JSON.stringify(body) });

/** The activity log, newest first (owners): { items, more }. query: see state/activity.js. */
export const listActivity = (query) => request(`/audit?${query}`);
/** The same entries as an Excel file; a plain link: the browser downloads it. */
export const activityFileUrl = (query) => `${BASE}/audit/export.xlsx?${query}`;

/** A report as a file to download: format pdf, pptx (PowerPoint) or xlsx (Excel). */
export const reportFileUrl = (runId, format) => `${BASE}/runs/${runId}/report.${format}`;
/** The newest final report of an analysis as a file. */
export const finalReportFileUrl = (analysisId, format) => `${BASE}/analyses/${analysisId}/final-report.${format}`;

/** URL of the run's live event stream (Server-Sent Events). */
export const runEventsUrl = (runId) => `${BASE}/runs/${runId}/events`;
/** GET /health answers 503 with the same body when a database is down; both are an answer here. */
export const getHealth = () =>
  request('/health').catch((err) => ({ status: 'degraded', checks: {}, detail: err.message }));
