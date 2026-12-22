import { describe, expect, it } from 'vitest';

import { analysesOf, asksForApproval, isPlanShown, itemState, landed, nameFromBrief, progress, yesMeans } from './plan';

const item = (id, status, more = {}) => ({ id, kind: 'new', status, note: null, run_status: null, ...more });
const plan = (status, ...items) => ({ status, items });

describe('plan of a dashboard', () => {
  it('names a new dashboard by the first words of its brief', () => {
    expect(nameFromBrief('  Sales   by branch ')).toBe('Sales by branch');
    expect(nameFromBrief('Sales of all branches and the best dishes', 20)).toBe('Sales of all…');
    expect(nameFromBrief('x'.repeat(80), 10)).toBe(`${'x'.repeat(10)}…`);
  });

  it('says where each item is', () => {
    expect(itemState(item(1, 'running', { run_status: 'running' }))).toEqual({ text: 'Working…', tone: 'run' });
    expect(itemState(item(1, 'running', { run_status: 'awaiting_approval' })).text).toBe('Waits for your approval');
    expect(itemState(item(1, 'failed', { note: 'You rejected its SQL.' }))).toEqual({ text: 'You rejected its SQL.', tone: 'bad' });
    expect(itemState(item(1, 'added')).tone).toBe('ok');
    expect(itemState(item(1, 'added', { note: 'Check it.' }))).toEqual({ text: 'Check it.', tone: 'wait' });
  });

  it('asks for an approval only while the analysis waits for one', () => {
    expect(asksForApproval(item(1, 'running', { run_status: 'awaiting_approval' }))).toBe(true);
    expect(asksForApproval(item(1, 'failed', { run_status: 'awaiting_approval' }))).toBe(false);
  });

  it('counts only what the user wanted', () => {
    expect(progress(plan('building', item(1, 'added'), item(2, 'left_out'), item(3, 'waiting')))).toBe('1 of 2 on the dashboard');
  });

  it('disappears when everything is on the dashboard', () => {
    expect(isPlanShown(null)).toBe(false);
    expect(isPlanShown(plan('proposed'))).toBe(true);
    expect(isPlanShown(plan('done', item(1, 'added'), item(2, 'left_out')))).toBe(false);
    expect(isPlanShown(plan('done', item(1, 'added'), item(2, 'failed')))).toBe(true);
  });

  it('says what a yes does', () => {
    const existing = item(1, 'proposed', { kind: 'existing' });
    expect(yesMeans([existing])).toBe('1 is added now.');
    expect(yesMeans([existing, item(2, 'proposed')])).toBe(
      '1 is added now. 1 new analysis starts. You approve its SQL, then its result comes here.');
    expect(yesMeans([item(1), item(2)])).toMatch(/^2 new analyses run one after another/);
  });

  it('notices when a card has landed', () => {
    const before = plan('building', item(1, 'running'), item(2, 'waiting'));
    const after = plan('building', item(1, 'added'), item(2, 'running'));
    expect(landed(before)).not.toBe(landed(after));
    expect(landed(before)).toBe(landed(plan('building', item(1, 'running', { run_status: 'running' }), item(2, 'waiting'))));
  });

  it('notices when an analysis has started or waits', () => {
    const run = (status) => plan('building', item(1, 'running', { kind: 'new', run_id: 'r1', run_status: status }));
    expect(analysesOf(null)).toBe('');
    expect(analysesOf(plan('building', item(1, 'waiting', { kind: 'new' })))).toBe('');
    expect(analysesOf(run('running'))).not.toBe(analysesOf(run('awaiting_approval')));
  });
});
