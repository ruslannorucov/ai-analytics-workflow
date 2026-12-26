// The activity log (owners): what the page asks the server for, and an entry in words.

/** The kinds of actions the server can filter by (AREAS in backend/app/audit/actions.py). */
export const AREAS = [
  ['logins', 'Logins'],
  ['people', 'People and roles'],
  ['analyses', 'Questions and analyses'],
  ['approvals', 'Approvals (plan, SQL)'],
  ['views', 'Opened'],
  ['exports', 'Exports'],
  ['files', 'Files'],
  ['dashboards', 'Dashboards'],
  ['platform', 'Platform'],
];

export const NO_FILTERS = { from: '', to: '', userId: '', area: '', text: '' };

/** The filters as the query of GET /audit. Days are days of the reader, "to" included. */
export function activityQuery(filters, more = {}) {
  const query = new URLSearchParams();
  const put = (name, value) => value && query.set(name, value);
  put('since', filters.from && startOf(filters.from).toISOString());
  put('until', filters.to && startOf(filters.to, 1).toISOString());
  put('user_id', filters.userId);
  put('area', filters.area);
  put('text', filters.text.trim());
  Object.entries(more).forEach(([name, value]) => put(name, value));
  return query.toString();
}

function startOf(day, plusDays = 0) {
  const [year, month, date] = day.split('-').map(Number);
  return new Date(year, month - 1, date + plusDays);
}

const inWords = (value) => (Array.isArray(value) ? value.join(', ') : String(value));

/** Everything an entry says besides its SQL: [["Question", "Why ..."], ...]. */
export function detailLines(entry) {
  const lines = Object.entries(entry.details)
    .filter(([name]) => name !== 'sql')
    .map(([name, value]) => [name.charAt(0).toUpperCase() + name.slice(1).replace(/_/g, ' '), inWords(value)]);
  return entry.address ? [...lines, ['Address', entry.address]] : lines;
}

/** The one line of an entry that says most. */
export function summary({ details }) {
  if (details.sql?.length) return details.sql.map((query) => query.purpose).filter(Boolean).join('; ') || 'SQL';
  const first = ['reason', 'question', 'started', 'role', 'access', 'new_name', 'result', 'format', 'filters', 'change'].find(
    (name) => details[name] != null && typeof details[name] !== 'number',
  );
  return first ? inWords(details[first]) : '';
}

/** Where an object of the log can be opened; null: nowhere. */
export function objectHash({ target_type: type, target_id: id }) {
  return ['analysis', 'dashboard'].includes(type) ? `#${type}=${encodeURIComponent(id)}` : null;
}
