// The plan of a dashboard from a brief, without React. The server keeps it and says how far each
// item is; nothing here guesses progress.

/** The name a new dashboard has until the agent names it: the first words of the brief. */
export function nameFromBrief(brief, limit = 60) {
  const words = brief.trim().replace(/\s+/g, ' ');
  if (words.length <= limit) return words;
  return `${words.slice(0, limit).replace(/\s\S*$/, '')}…`;
}

/** What an item waits for or what came of it: { text, tone } (tone: ok | wait | bad | muted | run). */
export function itemState(item) {
  if (item.status === 'added') return item.note ? { text: item.note, tone: 'wait' } : { text: 'On the dashboard', tone: 'ok' };
  if (item.status === 'failed') return { text: item.note ?? 'It did not work.', tone: 'bad' };
  if (item.status === 'waiting') return { text: 'Waits for its turn', tone: 'muted' };
  if (item.status === 'running') {
    return asksForApproval(item) ? { text: 'Waits for your approval', tone: 'wait' } : { text: 'Working…', tone: 'run' };
  }
  return { text: '', tone: 'muted' };
}

/** Its SQL is ready and a person has to approve it. */
export const asksForApproval = (item) => item.status === 'running' && item.run_status === 'awaiting_approval';

/** The items the user said yes to. */
export const wantedItems = (plan) => plan.items.filter((item) => item.status !== 'left_out');

/** "2 of 4 on the dashboard" */
export function progress(plan) {
  const wanted = wantedItems(plan);
  return `${wanted.filter((item) => item.status === 'added').length} of ${wanted.length} on the dashboard`;
}

/** Whether the page still shows the plan: not when it ended and everything is on the dashboard. */
export function isPlanShown(plan) {
  if (!plan) return false;
  return plan.status !== 'done' || wantedItems(plan).some((item) => item.status === 'failed' || item.note);
}

/** What a yes to these items does: "2 are added now. 1 new analysis starts; you approve its SQL." */
export function yesMeans(items) {
  const existing = items.filter((item) => item.kind === 'existing').length;
  const fresh = items.length - existing;
  return [
    existing > 0 && `${existing} ${existing === 1 ? 'is' : 'are'} added now.`,
    fresh === 1 && '1 new analysis starts. You approve its SQL, then its result comes here.',
    fresh > 1 && `${fresh} new analyses run one after another. You approve the SQL of each, then its result comes here.`,
  ].filter(Boolean).join(' ');
}

/** Changes when an analysis of the plan starts, waits or ends: the sidebar lists it. */
export const analysesOf = (plan) =>
  (plan?.items ?? []).filter((item) => item.kind === 'new' && item.run_id).map((item) => `${item.run_id}:${item.run_status}`).join();

/** Changes when the cards of the dashboard did: a result has landed, or the plan has ended. */
export const landed = (plan) => (plan ? `${plan.status}/${plan.items.filter((item) => item.status === 'added').map((item) => item.id).join()}` : '');
