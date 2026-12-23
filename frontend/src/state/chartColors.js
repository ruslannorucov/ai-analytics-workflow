// Chart colours: the same ramps and rules as backend/app/agents/chart_colors.py, so a
// chart has the same colours on screen and in the PDF, PowerPoint and Excel files.
// Seven steps per hue, light to dark (OKLab), each readable on the light and the dark
// chart surface (2:1; the middle step 4:1), so one set serves both themes.

export const RAMPS = {
  green: ['#6eb891', '#5ba881', '#489971', '#348961', '#1c7a52', '#006a44', '#035939'],
  blue: ['#6bacfe', '#549bf4', '#418be4', '#2c7ad5', '#136ac6', '#025bb0', '#024c96'],
  orange: ['#fb8c59', '#eb7a45', '#da682f', '#ca5613', '#b54800', '#9d3e00', '#863401'],
  purple: ['#b699ff', '#a885fa', '#9974eb', '#8a63dc', '#7c52cd', '#6e40be', '#612daf'],
  red: ['#ff8780', '#fa6a65', '#ea5754', '#d94343', '#c92c32', '#b8081f', '#9f0219'],
  teal: ['#54b9b8', '#3ca9a8', '#1f9999', '#058888', '#067777', '#066767', '#065756'],
  gray: ['#a3aca7', '#929b97', '#828c87', '#737c77', '#636d68', '#555e59', '#464f4b'],
};
export const HUES = Object.keys(RAMPS);
const MID = 3;
export const MUTED = RAMPS.gray[0];
export const ZERO = RAMPS.gray[1];
const POINT_MODES = new Set(['by_value', 'highlight', 'diverging']);

export const hue = (name) => RAMPS[name][MID];

const number = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** A category matches without regard to case; a period matches its dates ("2018-03" is "2018-03-01"). */
function matches(wanted, value) {
  const have = value == null ? '' : String(value).trim().toLowerCase();
  const want = String(wanted).trim().toLowerCase();
  return have === want || (/^\d{4}-\d{2}/.test(want) && have.startsWith(want));
}

/** The colour of each value column; `fallback` is the theme's default palette. */
export function seriesColors(chart, fallback) {
  const colors = chart.colors;
  const hues = colors?.mode === 'series' ? colors.hues ?? [] : [];
  return chart.y.map((_, i) => (i < hues.length ? hue(hues[i]) : fallback[i % fallback.length]));
}

// The place in the default palette (green, orange, blue, violet, magenta) that looks most like a hue.
const NEAREST_DEFAULT = { green: 0, teal: 0, orange: 1, red: 1, blue: 2, purple: 3 };

/**
 * Colours for a chart with one line per category, in order: the hue a person chose, then the
 * default palette without its colour closest to that hue, so that no two lines look alike.
 */
export function lineColors(chart, fallback) {
  const chosen = chart.colors?.mode === 'series' ? chart.colors.hues?.[0] : null;
  if (!chosen) return fallback;
  return [hue(chosen), ...fallback.filter((_, i) => i !== NEAREST_DEFAULT[chosen])];
}

/** One colour per bar for by_value, highlight and diverging; null for the other charts. */
export function pointColors(chart, rows) {
  const colors = chart.colors;
  if (!colors || !POINT_MODES.has(colors.mode) || chart.type === 'line' || chart.y.length !== 1) return null;
  const values = rows.map((row) => number(row[chart.y[0]]));
  const hues = colors.hues ?? [];
  if (colors.mode === 'by_value') {
    const ramp = RAMPS[hues[0] ?? 'green'];
    const known = values.filter((v) => v !== null);
    if (!known.length) return values.map(() => MUTED);
    const low = Math.min(...known);
    const high = Math.max(...known);
    return values.map((v) => {
      if (v === null) return MUTED;
      let t = high === low ? 1 : (v - low) / (high - low);
      if (colors.order === 'low_dark') t = 1 - t;
      return ramp[Math.round(t * (ramp.length - 1))];
    });
  }
  if (colors.mode === 'diverging') {
    const positive = hue(hues[0] ?? 'blue');
    const negative = hue(hues[1] ?? 'red');
    return values.map((v) => (v === null ? MUTED : v > 0 ? positive : v < 0 ? negative : ZERO));
  }
  const color = hue(hues[0] ?? 'green');
  const marked = new Set(
    rows.flatMap((row, i) => ((colors.highlight ?? []).some((h) => matches(h, row[chart.x])) ? [i] : [])),
  );
  const ranked = values.map((v, i) => [v, i]).filter(([v]) => v !== null).sort((a, b) => a[0] - b[0]);
  if (colors.top) ranked.slice(-colors.top).forEach(([, i]) => marked.add(i));
  if (colors.bottom) ranked.slice(0, colors.bottom).forEach(([, i]) => marked.add(i));
  return rows.map((_, i) => (marked.has(i) ? color : MUTED));
}

/**
 * The chart's colours after an edit in the chart editor, or null when they no longer fit
 * (the same rules as the backend's check_colors): shading, highlights and positive/negative
 * colours need bars with one value column, and named highlights need the same categories.
 */
export function fitColours(chart, before) {
  const colors = chart.colors;
  if (!colors) return { ...chart, colors: null };
  if (colors.mode === 'series') {
    const hues = (colors.hues ?? []).slice(0, chart.y.length);
    return { ...chart, colors: hues.length ? { ...colors, hues } : null };
  }
  const bars = chart.type !== 'line' && chart.y.length === 1;
  const sameCategories = chart.x === before.x && chart.query === before.query;
  const named = colors.mode === 'highlight' && (colors.highlight ?? []).length > 0;
  return { ...chart, colors: bars && (sameCategories || !named) ? colors : null };
}
