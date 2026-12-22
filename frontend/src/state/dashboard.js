// A dashboard without React: which numbers a branch shows, days, and how changes are worded.
// Every number comes from the server; nothing here computes one, except the length of a bar.

const DAY_MS = 86400000;
const NOTABLE_PCT = 5; // smaller changes are normal from week to week: no colour

/** The numbers for the chosen branch; all together when it is null or not there on this day. */
export const scopeNumbers = (numbers, name) => numbers.scopes.find((s) => s.name === name) ?? numbers.scopes[0];

const utc = (day) => new Date(`${day}T00:00:00Z`);

/** "2026-12-21" plus a number of days. */
export const addDays = (day, count) => new Date(utc(day).getTime() + count * DAY_MS).toISOString().slice(0, 10);

const format = (day, options) => utc(day).toLocaleDateString('en-GB', { timeZone: 'UTC', ...options });
/** "21 Dec" */
export const shortDay = (day) => format(day, { day: 'numeric', month: 'short' });
/** "Mon, 21 Dec 2026" */
export const longDay = (day) => format(day, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });

/** The days the arrows lead to (null: no data further back or ahead). */
export function neighbours({ first_day: first, latest_day: latest, numbers: { day } }) {
  return { previous: day > first ? addDays(day, -1) : null, next: day < latest ? addDays(day, 1) : null };
}

/** "+3.4%", "−8.7%", "0.0%"; '' when there is nothing to compare with. */
export function changeText(pct) {
  if (pct == null) return '';
  const size = `${Math.abs(pct).toFixed(1)}%`;
  if (pct > 0) return `+${size}`;
  return pct < 0 ? `−${size}` : size;
}

/** The colour of a change: up, down, or none for the usual ups and downs. */
export function changeTone(pct) {
  if (pct == null || Math.abs(pct) < NOTABLE_PCT) return 'flat';
  return pct > 0 ? 'up' : 'down';
}

/** A number with exactly the decimals its indicator asks for. */
export const amount = (value, decimals = 0) =>
  value == null ? '–' : value.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });

/** The sentence under the title: the first indicator against a usual day. */
export function headline(numbers, scope) {
  if (!scope.has_data) return `No sales were recorded on this ${numbers.weekday}.`;
  const [kpi] = scope.kpis;
  const where = scope.name ? `${scope.label}: ${kpi.label.toLowerCase()}` : kpi.label;
  if (kpi.change_pct == null) return `${where} cannot be compared yet: too few earlier ${numbers.weekday}s.`;
  if (kpi.change_pct === 0) return `${where} the same as on a usual ${numbers.weekday}.`;
  const size = `${Math.abs(kpi.change_pct).toFixed(1)}%`;
  return `${where} ${size} ${kpi.change_pct > 0 ? 'above' : 'below'} a usual ${numbers.weekday}`;
}

/** The branches side by side: the first indicator of each one. */
export const scopeItems = (numbers) =>
  numbers.scopes
    .filter((s) => s.name !== null)
    .map(({ name, kpis: [kpi] }) => ({ item: name, value: kpi.value, usual: kpi.usual, change_pct: kpi.change_pct }));

/** Bars with their lengths in percent of the longest value or usual value. */
export function bars(items) {
  const longest = Math.max(...items.flatMap((i) => [i.value ?? 0, i.usual ?? 0]), 0) || 1;
  const width = (value) => (value == null ? null : (Math.max(value, 0) / longest) * 100);
  return items.map((i) => ({ ...i, width: width(i.value) ?? 0, mark: width(i.usual) }));
}

/** Questions to start with: one the dashboard answers, one about the biggest change, which needs an analysis. */
export function suggestions(numbers) {
  const changed = scopeItems(numbers).filter((i) => i.change_pct != null);
  const [most] = changed.sort((a, b) => Math.abs(b.change_pct) - Math.abs(a.change_pct));
  return [
    'What stands out on this day?',
    'What does “usual” mean here?',
    ...(most?.change_pct ? [`Why were ${most.item} sales ${most.change_pct > 0 ? 'above' : 'below'} usual?`] : []),
  ];
}
