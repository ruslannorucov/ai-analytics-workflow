// The date slicer without React: a line of days, months or years with a handle at each end.
//
// The line has one cell per unit; the handles stand on the edges between the cells. Edge 0 is the
// left end, edge n the right one, so a range covers the cells from start to end - 1.
// Days are ISO texts ("2026-11-30"), which compare like dates.

const DAY_MS = 86_400_000;
const utc = (iso) => Date.parse(`${iso}T00:00:00Z`);
const iso = (ms) => new Date(ms).toISOString().slice(0, 10);
const addDays = (day, n) => iso(utc(day) + n * DAY_MS);
const months = (day) => Number(day.slice(0, 4)) * 12 + Number(day.slice(5, 7)) - 1;
const monthStart = (n) => `${String(Math.floor(n / 12)).padStart(4, '0')}-${String((n % 12) + 1).padStart(2, '0')}-01`;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export const SLICERS = [
  { id: 'day', label: 'Days' },
  { id: 'month', label: 'Months' },
  { id: 'year', label: 'Years' },
];

/** The steps when nobody chose: days for up to two months of data, months for up to four years. */
export function usualSlicer(first, last) {
  const days = (utc(last) - utc(first)) / DAY_MS + 1;
  return days <= 62 ? 'day' : days <= 4 * 366 ? 'month' : 'year';
}

/** Which cell of the line a day is in. */
function cellOf(day, unit, first) {
  if (unit === 'day') return Math.round((utc(day) - utc(first)) / DAY_MS);
  if (unit === 'month') return months(day) - months(first);
  return Number(day.slice(0, 4)) - Number(first.slice(0, 4));
}

/** The first day of a cell. */
function startOf(cell, unit, first) {
  if (unit === 'day') return addDays(first, cell);
  if (unit === 'month') return monthStart(months(first) + cell);
  return `${String(Number(first.slice(0, 4)) + cell).padStart(4, '0')}-01-01`;
}

export const cellCount = (unit, first, last) => cellOf(last, unit, first) + 1;

/** The filter for the cells between two edges. The whole line is "All dates", which stays right when new data comes. */
export function dateOf([from, to], unit, first, last) {
  if (from <= 0 && to >= cellCount(unit, first, last)) return { preset: 'all_dates' };
  return { start: startOf(from, unit, first), end: addDays(startOf(to, unit, first), -1) };
}

/**
 * The days of a filter, to show it on the line. The server counts them for each data source (days_of in
 * fields.py, the same rules); with several sources this is the one with the newest data.
 */
export function daysOf(date, first, last) {
  if (date.start) return [date.start, date.end];
  const next = addDays(last, 1);
  const back = (n) => {
    const month = monthStart(months(next) - n);
    const length = new Date(Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5, 7)), 0)).getUTCDate();
    return `${month.slice(0, 8)}${String(Math.min(Number(next.slice(8)), length)).padStart(2, '0')}`;
  };
  if (date.last) {
    const { last: n, unit } = date;
    if (unit === 'day' || unit === 'week') return [addDays(next, -n * (unit === 'week' ? 7 : 1)), last];
    return [back(n * (unit === 'year' ? 12 : 1)), last];
  }
  const month = `${last.slice(0, 7)}-01`;
  switch (date.preset) {
    case 'last_7_days': return [addDays(next, -7), last];
    case 'last_30_days': return [addDays(next, -30), last];
    case 'last_90_days': return [addDays(next, -90), last];
    case 'this_month': return [month, last];
    case 'last_month': return [monthStart(months(last) - 1), addDays(month, -1)];
    case 'this_year': return [`${last.slice(0, 4)}-01-01`, last];
    default: return [first, last];
  }
}

/** The edges of a filter on the line, inside it. Without a filter: the whole line. */
export function edgesOf(date, unit, first, last) {
  const n = cellCount(unit, first, last);
  if (!date) return [0, n];
  const [start, end] = daysOf(date, first, last);
  const from = Math.min(Math.max(cellOf(start, unit, first), 0), n - 1);
  return [from, Math.min(Math.max(cellOf(end, unit, first) + 1, from + 1), n)];
}

/** A handle was moved: it stops one cell before the other one. */
export const moved = ([from, to], handle, edge) => (
  handle === 'from' ? [Math.min(edge, to - 1), to] : [from, Math.max(edge, from + 1)]);

/** "Sep 2026" for a month, "2026" for a year, "1 Sep 2026" for a day. */
export function cellText(cell, unit, first) {
  const day = startOf(cell, unit, first);
  if (unit === 'year') return day.slice(0, 4);
  const month = `${MONTHS[Number(day.slice(5, 7)) - 1]} ${day.slice(0, 4)}`;
  return unit === 'month' ? month : `${Number(day.slice(8))} ${month}`;
}

/**
 * The words under the line: [{ from, to, text, year }] with the edges each one stands between. A click takes
 * its cells. Days are named by month. What does not fit (room: how many words) is joined: every
 * third month, every fifth year.
 */
export function marksOf(unit, first, last, room) {
  const n = cellCount(unit, first, last);
  const by = unit === 'day' ? 'month' : unit;
  const count = cellCount(by, first, last);
  const step = [1, 2, 3, 6, 12, 24, 60, 120].find((s) => count / s <= Math.max(room, 1)) ?? count;
  const marks = [];
  for (let cell = 0; cell < count; cell += step) {
    const start = startOf(cell, by, first);
    const end = startOf(Math.min(cell + step, count), by, first);
    const text = by === 'year' ? start.slice(0, 4) : MONTHS[Number(start.slice(5, 7)) - 1];
    const year = by === 'month' && (cell === 0 || start.slice(0, 4) !== startOf(cell - step, by, first).slice(0, 4))
      ? start.slice(0, 4) : '';
    marks.push({
      from: Math.max(cellOf(start, unit, first), 0),
      to: Math.min(cellOf(end, unit, first), n),
      text, year,
    });
  }
  // On a phone "2025" and "2026" under December and January would touch: the new year is enough.
  if (marks[1]?.year && room < marks.length * 1.4) marks[0].year = '';
  return marks;
}
