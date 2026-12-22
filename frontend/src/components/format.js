// Display helpers: statuses, durations and numbers in the words the UI uses.

// Status of a node, a checkpoint or a run -> label and pill colour class.
export const STATUS = {
  pending: { label: 'Waiting', tone: 'muted' },
  running: { label: 'Working', tone: 'run' },
  awaiting_approval: { label: 'Needs you', tone: 'wait' },
  completed: { label: 'Done', tone: 'ok' },
  needs_review: { label: 'Check result', tone: 'wait' },
  failed: { label: 'Failed', tone: 'bad' },
  rejected: { label: 'Rejected', tone: 'bad' },
  cancelled: { label: 'Stopped', tone: 'muted' },
  skipped: { label: 'Skipped', tone: 'muted' },
};
export const statusInfo = (status) => STATUS[status] ?? { label: status, tone: 'muted' };

// Short names for the chat and the workflow nodes (the backend labels are longer).
export const SHORT_NAMES = {
  excel: 'Excel Agent',
  orchestrator: 'Orchestrator',
  sql_analysis: 'SQL Agent',
  plan_review: 'Plan review',
  sql_review: 'SQL review',
  data_quality: 'Data Quality',
  insight: 'Insight',
};
export const shortName = (id, fallback) => SHORT_NAMES[id] ?? fallback ?? id;

export function formatDuration(ms) {
  if (ms == null || Number.isNaN(ms)) return '';
  const seconds = Math.max(0, Math.round(ms / 1000));
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes} min ${seconds % 60} s`;
}

/** "0:42" since the run started: the time column of the activity list. */
export function clock(fromIso, atIso) {
  const seconds = Math.max(0, Math.round((Date.parse(atIso) - Date.parse(fromIso)) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

export const formatNumber = (value) =>
  typeof value === 'number' ? value.toLocaleString('en-US', { maximumFractionDigits: 2 }) : String(value ?? '');

/** Cost estimate in US dollars: "$0.0042" for small runs, "$1.25" from one cent up. */
export function formatCost(usd) {
  if (typeof usd !== 'number' || Number.isNaN(usd)) return '';
  if (usd > 0 && usd < 0.0001) return '< $0.0001';
  return `$${usd.toFixed(usd < 0.01 ? 4 : 2)}`;
}

export function formatMetric(metric) {
  const unit = metric.unit === '%' ? '%' : '';
  return `${formatNumber(metric.value)}${unit}`;
}

/** "q1_late_delivery_pct_max" -> "Late delivery pct max", when a metric has no description. */
export function humanize(name) {
  const text = name.replace(/^q\d+_/, '').replace(/_/g, ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * Error messages of the server name moments in UTC ("2026-12-23 08:00 UTC"), because it does
 * not know who reads them. Here they become the reader's own time: "12:00 tomorrow".
 */
export function localTimes(text, { now = new Date(), timeZone } = {}) {
  const dayOf = (date) => date.toLocaleDateString('en-US', { day: 'numeric', month: 'short', timeZone });
  return String(text ?? '').replace(/(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}) UTC/g, (match, day, time) => {
    const date = new Date(`${day}T${time}:00Z`);
    if (Number.isNaN(date.getTime())) return match;
    const clockTime = date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone });
    if (dayOf(date) === dayOf(now)) return `${clockTime} today`;
    if (dayOf(date) === dayOf(new Date(now.getTime() + 86400000))) return `${clockTime} tomorrow`;
    return `${clockTime} on ${dayOf(date)}`;
  });
}

/** "22 Dec 2026" */
export const formatDay = (iso) =>
  new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });

/** "2026-12-01", a day without a time, as "1 Dec 2026" in every time zone. */
export const formatDate = (day) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

/** "22 Dec 2026, 06:20" */
export const formatMoment = (iso) =>
  `${formatDay(iso)}, ${new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`;

/** Shown when a demo visitor changes something without the access code (HTTP 401). */
export const NEEDS_CODE = 'Changes in this demo need the access code. Start an analysis once to enter it.';

export function relativeDay(iso) {
  const date = new Date(iso);
  const today = new Date();
  const days = Math.round((new Date(today.toDateString()) - new Date(date.toDateString())) / 86400000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  return date.toLocaleDateString('en-US', { day: 'numeric', month: 'short' });
}
