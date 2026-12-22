// Dashboards without React: the open one, long lists, and how a card is described.
// Every number and the place of every card come from the server.

import { formatDate, humanize } from '../components/format';

/** The open "dashboard" while a new one gets its name (#dashboard=new). */
export const NEW_DASHBOARD = 'new';

/** What the server needs to copy a result: the run, and its chart or the name of its number. */
export const chartCard = (runId, chart) => ({ run_id: runId, chart });
export const numberCard = (runId, metric) => ({ run_id: runId, metric: metric.name });

/** The tiles and the charts of a dashboard; the server already put the cards in page order. */
export const cardGroups = (cards) => ({
  numbers: cards.filter((card) => card.size === 'number'),
  charts: cards.filter((card) => card.size !== 'number'),
});

/** "2 charts and numbers from 3 data sources": what is on the page, '' when it is empty. */
export function summary(cards) {
  if (cards.length === 0) return '';
  const count = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`;
  const { numbers, charts } = cardGroups(cards);
  const what = [charts.length && count(charts.length, 'chart'), numbers.length && count(numbers.length, 'number')]
    .filter(Boolean).join(' and ');
  return `${what} from ${count(new Set(cards.map((card) => card.dataset)).size, 'data source')}`;
}

// -- the period of a card (CardPeriod of the server) ---------------------------------------------

/** "1 Sep – 30 Nov 2026", "up to 30 Nov 2026", or '' when the days are not known. */
export function periodText({ start, end }) {
  if (!end) return start ? `from ${formatDate(start)}` : '';
  if (!start) return `up to ${formatDate(end)}`;
  if (start === end) return formatDate(end);
  const [from, to] = [formatDate(start), formatDate(end)];
  return `${from.slice(-4) === to.slice(-4) ? from.slice(0, -5) : from} – ${to}`;
}

/** What each choice means for this card, with its real dates. */
export function periodHints(period) {
  const now = periodText(period);
  const next = period.next && `Once the data reaches ${formatDate(period.next.data_end)}: ${periodText(period.next)}.`;
  return {
    rolling: ['Refreshed every day.', next].filter(Boolean).join(' '),
    fixed: now ? `Stays ${now}.` : 'Its numbers do not change.',
  };
}

/**
 * The first `limit` items of a long list, and the open one when it is further down.
 * One item more than the limit is shown too: "Show all" would take its place.
 */
export function shortList(items, limit, activeId, all = false) {
  if (all || items.length <= limit + 1) return items;
  return items.filter((item, i) => i < limit || item.id === activeId);
}

// -- the Edit mode --------------------------------------------------------------------------
// A draft holds only what changed; Save sends it as one request, Cancel throws it away.

export const newDraft = (view) => ({ title: view.title, cards: {}, removed: [] });

/** The draft with a change of one card: { chart }, { title } (of a number), { brief } or { period: mode }. */
export const changeCard = (draft, id, change) => ({
  ...draft,
  cards: { ...draft.cards, [id]: { ...draft.cards[id], ...change } },
});

/** The card as it looks with the draft. */
export function draftCard(card, draft) {
  const change = draft?.cards[card.id];
  if (!change) return card;
  return {
    ...card,
    chart: change.chart ?? card.chart,
    metric: change.title === undefined ? card.metric : { ...card.metric, description: change.title },
    brief: change.brief ?? card.brief,
    period: change.period ? { ...card.period, mode: change.period } : card.period,
  };
}

/** What Save sends (see editDashboard), or null when nothing is different. */
export function draftChanges(view, draft) {
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const cards = view.cards.filter((card) => !draft.removed.includes(card.id)).flatMap((card) => {
    const { chart, title, brief, period } = draft.cards[card.id] ?? {};
    const change = {
      ...(chart && !same(chart, card.chart) && { chart }),
      ...(title !== undefined && title !== card.metric.description && { title }),
      ...(brief !== undefined && brief !== card.brief && { brief }),
      ...(period && period !== card.period.mode && { period }),
    };
    return Object.keys(change).length > 0 ? [{ id: card.id, ...change }] : [];
  });
  const title = draft.title.trim();
  const changes = {
    ...(title !== view.title && { title }),
    ...(cards.length > 0 && { cards }),
    ...(draft.removed.length > 0 && { remove: draft.removed }),
  };
  return Object.keys(changes).length > 0 ? changes : null;
}

/** Why the draft cannot be saved, or null. */
export function draftProblem(view, draft) {
  if (!draft.title.trim()) return 'The dashboard needs a name.';
  const empty = view.cards.some((card) => {
    const { chart, title } = draft.cards[card.id] ?? {};
    return !draft.removed.includes(card.id) && ((chart && !chart.title.trim()) || (title !== undefined && !title.trim()));
  });
  return empty ? 'Every chart and number needs a title.' : null;
}

// -- "Add chart" ------------------------------------------------------------------------------

/** Lower case, without accents, so that "satis" finds "Satış" ("ı" has no accent to remove). */
const plain = (text) => text.toLowerCase().normalize('NFKD').replace(/\p{M}/gu, '').replace(/ı/g, 'i');

/**
 * The results whose words fit the search: of the chart or number, its analysis or its data
 * source. Each item is what the list shows: { key, card (what the server needs), title, ... }.
 */
export function findResults(runs, search) {
  const words = plain(search).split(/\s+/).filter(Boolean);
  return runs.flatMap((run) => {
    const from = [run.analysis_title, run.question ?? '', run.dataset_name];
    const items = [
      ...run.charts.map(({ chart, added }, i) => ({
        key: `${run.run_id}/chart/${i}`, card: chartCard(run.run_id, chart), title: chart.title, text: chart.caption, added,
      })),
      ...run.numbers.map(({ metric, added }) => ({
        key: `${run.run_id}/${metric.name}`, card: numberCard(run.run_id, metric), metric,
        title: metric.description || humanize(metric.name), text: humanize(metric.name), added,
      })),
    ].filter((item) => {
      const text = plain([item.title, item.text, ...from].join(' '));
      return words.every((word) => text.includes(word));
    });
    return items.length > 0 ? [{ run, items }] : [];
  });
}

// -- deleting an analysis -----------------------------------------------------------------------

/** What the question "Delete this analysis?" adds when its results are on dashboards ('' when not). */
export function usedOn(dashboards) {
  if (dashboards.length === 0) return '';
  const names = dashboards.slice(0, 3).map((d) => `“${d.title}”`);
  if (dashboards.length > 3) names.push(`${dashboards.length - 3} more`);
  const list = names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0];
  return `Its results are on the dashboard${dashboards.length > 1 ? 's' : ''} ${list}. They stay there, but you can no longer open the analysis behind them.`;
}
