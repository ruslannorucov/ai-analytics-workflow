// Dashboards without React: the open one, long lists, and how a card is described.
// Every number and the place of every card come from the server.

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

/**
 * The first `limit` items of a long list, and the open one when it is further down.
 * One item more than the limit is shown too: "Show all" would take its place.
 */
export function shortList(items, limit, activeId, all = false) {
  if (all || items.length <= limit + 1) return items;
  return items.filter((item, i) => i < limit || item.id === activeId);
}
