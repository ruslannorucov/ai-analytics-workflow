import { describe, expect, it } from 'vitest';

import {
  chatItems,
  continueNode,
  editableQuestion,
  chartEditMark,
  finalReportMark,
  mainRun,
  resultRuns,
  retryKind,
  runNote,
  takenOffers,
  calculationSource,
  DEFAULT_INVITATION,
  invitationSeen,
  invitationText,
  isAnalysisBusy,
  markInvitationSeen,
  mergeMessages,
  runLabel,
  unanswerableRuns,
  unmatchedNumbers,
} from './chat';

class MemoryStorage {
  constructor() {
    this.items = {};
  }
  getItem(key) {
    return this.items[key] ?? null;
  }
  setItem(key, value) {
    this.items[key] = String(value);
  }
}

describe('analysis chat', () => {
  it('uses the agent invitation or a default', () => {
    expect(invitationText({ chat_invitation: ' Suallarınız var? ' })).toBe('Suallarınız var?');
    expect(invitationText({ chat_invitation: '' })).toBe(DEFAULT_INVITATION);
    expect(invitationText(null)).toBe(DEFAULT_INVITATION);
  });

  it('waits while a run of the analysis works', () => {
    expect(isAnalysisBusy([{ status: 'completed' }, { status: 'awaiting_approval' }])).toBe(true);
    expect(isAnalysisBusy([{ status: 'completed' }, { status: 'rejected' }])).toBe(false);
    expect(isAnalysisBusy([])).toBe(false);
  });

  it('merges messages by id in seq order', () => {
    const merged = mergeMessages(
      [{ id: 1, seq: 1, content: 'a' }, { id: 2, seq: 2, content: 'b' }],
      [{ id: 4, seq: 4, content: 'd' }, { id: 3, seq: 3, content: 'c' }, { id: 2, seq: 2, content: 'B' }],
    );
    expect(merged.map((m) => m.content)).toEqual(['a', 'B', 'c', 'd']);
  });

  it('reads the numbers the check could not match', () => {
    expect(unmatchedNumbers({ details: { number_check: { unmatched: ['37'] } } })).toEqual(['37']);
    expect(unmatchedNumbers({ details: null })).toEqual([]);
  });

  it('remembers which invitations were shown', () => {
    const storage = new MemoryStorage();
    expect(invitationSeen('a1', storage)).toBe(false);
    markInvitationSeen('a1', storage);
    markInvitationSeen('a1', storage);
    expect(invitationSeen('a1', storage)).toBe(true);
    expect(JSON.parse(storage.getItem('chatInvitationsSeen'))).toEqual(['a1']);
    storage.setItem('chatInvitationsSeen', 'not json');
    expect(invitationSeen('a1', storage)).toBe(false);
    expect(invitationSeen('a1', undefined)).toBe(false);
  });

  it('names calculations by what they calculate', () => {
    const messages = [
      { id: 1, seq: 1, role: 'user', kind: 'question', content: 'And for SP?' },
      { id: 2, seq: 2, role: 'assistant', kind: 'calculation', run_id: 'r2', details: { task: 'Late rate in SP', title: 'SP late rate' } },
      { id: 3, seq: 3, role: 'user', kind: 'question', content: 'By week?' },
      { id: 4, seq: 4, role: 'assistant', kind: 'calculation', run_id: 'r3', details: { task: 'x'.repeat(60), title: null } },
    ];
    expect(calculationSource(messages, 'r2')).toEqual({ title: 'SP late rate', task: 'Late rate in SP', question: 'And for SP?' });
    expect(calculationSource(messages, 'r3').question).toBe('By week?');
    expect(calculationSource(messages, 'r1')).toBeNull();
    expect(runLabel({ id: 'r1', trigger: 'initial', question: 'Why?' }, messages)).toBe('Why?');
    expect(runLabel({ id: 'r2', trigger: 'chat', question: 'Late rate in SP' }, messages)).toBe('SP late rate');
    expect(runLabel({ id: 'r3', trigger: 'chat', question: 'y'.repeat(60) }, messages)).toBe(`${'y'.repeat(41)}…`);
  });
});

describe('calculations the data cannot answer', () => {
  it('are found by the result message that answers them', () => {
    const messages = [
      { id: 1, kind: 'calculation', run_id: 'r2', details: { task: 'Find Fexri' } },
      { id: 2, kind: 'answer', run_id: 'r2', details: { result_of: 2, status: 'failed', unanswerable: true } },
      { id: 3, kind: 'error', run_id: 'r3', details: { result_of: 3, status: 'failed' } },
    ];
    expect([...unanswerableRuns(messages)]).toEqual(['r2']);
    expect(unanswerableRuns([]).size).toBe(0);
  });
});

describe('chart edits and offers in the chat', () => {
  const messages = [
    { id: 1, seq: 1, role: 'assistant', kind: 'offer', details: { task: 'Late rate by state' } },
    { id: 2, seq: 2, role: 'assistant', kind: 'calculation', run_id: 'r2', details: { task: 'Late rate by state', offer: 1 } },
    { id: 3, seq: 3, role: 'assistant', kind: 'offer', details: { task: 'Late rate by city' } },
    { id: 4, seq: 4, role: 'assistant', kind: 'chart_edit', run_id: 'r1', details: { run_id: 'r1', version: 1 } },
    { id: 5, seq: 5, role: 'assistant', kind: 'chart_edit', run_id: 'r1', details: { run_id: 'r1', error: 'Chart 1: no column' } },
  ];

  it('knows which offers were taken', () => {
    expect([...takenOffers(messages)]).toEqual([1]);
  });

  it('marks the newest saved chart change of a run, not a refused one', () => {
    expect(chartEditMark(messages, 'r1')).toBe(4);
    expect(chartEditMark(messages, 'r2')).toBe(0);
  });
});

describe('the final report', () => {
  it('marks the newest final report message', () => {
    const messages = [
      { id: 1, kind: 'final_report', details: { version: 1 } },
      { id: 2, kind: 'answer' },
      { id: 3, kind: 'final_report', details: { version: 2 } },
    ];
    expect(finalReportMark(messages)).toBe(3);
    expect(finalReportMark([])).toBe(0);
  });

  it('combines only runs that ended with a report', () => {
    const runs = [
      { id: 'a', question: 'a', status: 'completed' },
      { id: 'b', question: 'b', status: 'needs_review' },
      { id: 'c', status: 'failed' },
      { id: 'd', status: 'completed' },
      { id: 'e', status: 'running' },
    ];
    const messages = [{ id: 9, run_id: 'd', details: { unanswerable: true } }];
    expect(resultRuns(runs, messages).map((r) => r.id)).toEqual(['a', 'b']);
  });
});

describe('trying again', () => {
  const question = { id: 1, seq: 1, role: 'user', kind: 'question', content: 'and for SP?' };
  const calculation = { id: 2, seq: 2, role: 'assistant', kind: 'calculation', run_id: 'r2', details: { title: 'SP late rate', task: 't' } };
  const stopped = { id: 3, seq: 3, role: 'assistant', kind: 'answer', run_id: 'r2', details: { result_of: 2, status: 'cancelled' } };

  it('offers it only for the newest message without a result', () => {
    const error = { id: 9, kind: 'error', run_id: null, details: null };
    expect(retryKind(error, [question, error])).toBe('message');
    expect(retryKind(error, [question, error, question])).toBeNull();
    expect(retryKind(stopped, [question, calculation, stopped])).toBe('run');
    expect(retryKind({ ...stopped, details: { result_of: 2, status: 'completed' } }, [{ ...stopped }])).toBeNull();
    const impossible = { ...stopped, details: { result_of: 2, status: 'failed', unanswerable: true } };
    expect(retryKind(impossible, [impossible])).toBeNull(); // the same data gives the same answer
  });

  it('a calculation run again keeps its name and its first question', () => {
    const again = { id: 4, seq: 4, role: 'user', kind: 'question', content: 'Run calculation 2 again.' };
    const second = { ...calculation, id: 5, seq: 5, run_id: 'r3', details: { ...calculation.details, retry_of: 'r2' } };
    const messages = [question, calculation, stopped, again, second];
    expect(calculationSource(messages, 'r3')).toEqual({ title: 'SP late rate', task: 't', question: 'and for SP?' });
    expect(runLabel({ id: 'r3', trigger: 'chat', question: 't' }, messages)).toBe('SP late rate');
  });

  it('the main analysis is the newest try with a result', () => {
    const run = (id, trigger, status) => ({ id, trigger, status });
    const [stopped1, done, chatRun, failed] = [
      run(1, 'initial', 'cancelled'), run(2, 'initial', 'completed'), run(3, 'chat', 'completed'), run(4, 'initial', 'failed'),
    ];
    expect(mainRun([stopped1, done, chatRun, failed])).toBe(done);
    expect(mainRun([stopped1, chatRun, failed])).toBe(failed);
  });

  it('tabs say why a run has no result', () => {
    expect(runNote({ id: 'r2', status: 'cancelled' }, [stopped])).toBe('Stopped');
    expect(runNote({ id: 'r2', status: 'failed' }, [])).toBe('Failed');
    expect(runNote({ id: 'r2', status: 'completed' }, [])).toBe('');
  });
});

describe('editing the newest question', () => {
  const m = (id, role, details = null) => ({ id, role, details });
  const ids = (items) => items.map((item) => (item.replaced ? item.replaced.map((r) => r.id) : item.id));

  it('folds what an edit replaced, also when it is edited twice', () => {
    const once = [m(1, 'user'), m(2, 'assistant'), m(3, 'user'), m(4, 'assistant'), m(5, 'user', { edit_of: 3 }), m(6, 'assistant')];
    expect(ids(chatItems(once))).toEqual([1, 2, [3, 4], 5, 6]);
    expect(ids(chatItems([...once, m(7, 'user', { edit_of: 5 })]))).toEqual([1, 2, [3, 4, 5, 6], 7]);
    expect(ids(chatItems([m(9, 'user', { edit_of: 1 })]))).toEqual([9]); // the old one is not loaded
  });

  it('offers it for a question the user wrote', () => {
    expect(editableQuestion([m(1, 'user'), m(2, 'assistant')]).id).toBe(1);
    expect(editableQuestion([m(1, 'user'), m(2, 'user', { button: true })])).toBeNull();
    expect(editableQuestion([])).toBeNull();
  });
});

describe('continuing and running again', () => {
  it('a run can continue until a later run has started', () => {
    const first = { id: 'a', seq: 1, started_at: 't' };
    expect(continueNode(first, [first, { id: 'b', seq: 2, started_at: null }], 'insight')).toBe('insight');
    expect(continueNode(first, [first, { id: 'b', seq: 2, started_at: 't' }], 'insight')).toBeNull();
    expect(continueNode(first, [first], null)).toBeNull();
  });

  it('a question that ran again counts once in the final report', () => {
    const run = (id, question) => ({ id, question, status: 'completed' });
    expect(resultRuns([run('a', 'q'), run('b', 'other'), run('c', 'q')], []).map((r) => r.id)).toEqual(['b', 'c']);
  });
});
