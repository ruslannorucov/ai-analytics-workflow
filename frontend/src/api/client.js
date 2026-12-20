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
export const listRuns = (limit = 30) => request(`/runs?limit=${limit}`);
export const getRun = (runId) => request(`/runs/${runId}`);
/** The datasets a question can be asked about: { default, items: [{ id, name, description, sample_questions, ... }] }. */
export const listDatasets = () => request('/datasets');
export const createRun = (question, dataset) =>
  request('/runs', { method: 'POST', body: JSON.stringify(dataset ? { question, dataset } : { question }) });
export const sendApproval = (runId, approved, feedback) =>
  request(`/runs/${runId}/approval`, {
    method: 'POST',
    body: JSON.stringify(approved ? { approved: true } : { approved: false, feedback: feedback || null }),
  });

/** Remove a finished run from the history (the server hides it; it still counts toward the daily budget). */
export const deleteRun = (runId) => request(`/runs/${runId}`, { method: 'DELETE' });

/** URL of the run's report as a PDF file (a plain link: the browser downloads it). */
export const reportPdfUrl = (runId) => `${BASE}/runs/${runId}/report.pdf`;

/** URL of the run's live event stream (Server-Sent Events). */
export const runEventsUrl = (runId) => `${BASE}/runs/${runId}/events`;
/** GET /health answers 503 with the same body when a database is down; both are an answer here. */
export const getHealth = () =>
  request('/health').catch((err) => ({ status: 'degraded', checks: {}, detail: err.message }));
