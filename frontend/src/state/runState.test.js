import { describe, expect, it } from 'vitest';

import recorded from '../test/completed-run.json';
import {
  applyEvent,
  buildRunState,
  capabilityGaps,
  edgeStatus,
  findingCheck,
  initialRunState,
  isUnanswerable,
  keyMetrics,
  openApproval,
  qualityReport,
  reviewStatus,
  sqlApprovals,
  UNANSWERABLE,
} from './runState';

// completed-run.json: the events of a real run (gemini-flash-lite-latest, local
// PostgreSQL with the Olist data), recorded from GET /runs/{id}/events.
const RUN = { id: recorded[0].run_id, question: recorded[0].payload.question, model: 'm', status: 'pending' };
const upTo = (type, nth = 1) => {
  let seen = 0;
  const index = recorded.findIndex((e) => e.event_type === type && ++seen === nth);
  return recorded.slice(0, index + 1);
};
const EDGE_PLAN = { id: 'orchestrator-sql_analysis', source: 'orchestrator', target: 'sql_analysis' };

describe('a stopped run', () => {
  const stop = (events, tail) => {
    const seq = events.at(-1).seq;
    return buildRunState(RUN, [...events, ...tail.map((e, i) => ({ created_at: events.at(-1).created_at, ...e, seq: seq + 1 + i }))]);
  };
  const cancelledStep = { event_type: 'node_failed', node_id: 'sql_analysis', payload: { status: 'cancelled', summary: 'Stopped.' } };
  const end = { event_type: 'run_completed', node_id: null, payload: { status: 'cancelled', error: 'The run was stopped.' } };

  it('is stopping until the step in progress has ended', () => {
    const working = upTo('approval_received');
    const asked = { event_type: 'cancel_requested', node_id: null, payload: {} };
    const stopping = stop(working, [asked]);
    expect([stopping.stopping, stopping.status]).toEqual([true, 'running']);
    const stopped = stop(working, [asked, cancelledStep, end]);
    expect([stopped.stopping, stopped.status, stopped.nodes.sql_analysis.status]).toEqual([false, 'cancelled', 'cancelled']);
  });

  it('no longer asks for the approval it was waiting for', () => {
    const state = stop(upTo('awaiting_approval'), [cancelledStep, end]);
    expect(openApproval(state)).toBeNull();
    expect(reviewStatus(state, 'sql_analysis')).toBe('cancelled');
  });
});

describe('run state from real events', () => {
  it('starts with every node pending', () => {
    const state = initialRunState(RUN);
    expect(state.status).toBe('pending');
    expect(state.nodes).toEqual({});
    expect(edgeStatus(state, EDGE_PLAN)).toBe('idle');
  });

  it('marks a node running only when node_started arrives', () => {
    const state = buildRunState(RUN, upTo('node_started'));
    expect(state.status).toBe('running');
    expect(state.nodes.orchestrator.status).toBe('running');
    expect(state.nodes.sql_analysis).toBeUndefined();
  });

  it('shows the latest log message as the node activity', () => {
    const state = buildRunState(RUN, upTo('log'));
    expect(state.nodes.orchestrator.activity).toBe(recorded[2].payload.message);
  });

  it('pauses for approval and offers the SQL to the reviewer', () => {
    const state = buildRunState(RUN, upTo('awaiting_approval'));
    expect(state.status).toBe('awaiting_approval');
    expect(state.nodes.sql_analysis.status).toBe('awaiting_approval');
    expect(reviewStatus(state, 'sql_analysis')).toBe('awaiting_approval');
    const approval = openApproval(state);
    expect(approval.attempt).toBe(1);
    expect(approval.queries[0].sql).toMatch(/SELECT/i);
    // the edge from the orchestrator carried the plan; its target still works
    expect(edgeStatus(state, EDGE_PLAN)).toBe('flowing');
  });

  it('records the decision and continues', () => {
    const state = buildRunState(RUN, upTo('approval_received'));
    expect(state.status).toBe('running');
    expect(openApproval(state)).toBeNull();
    expect(state.approvals[0].decision.approved).toBe(true);
    expect(reviewStatus(state, 'sql_analysis')).toBe('completed');
  });

  it('ends with the final status, the answer and the numbers behind it', () => {
    const state = buildRunState(RUN, recorded);
    expect(state.status).toBe('completed');
    expect(state.result.total_tokens).toBeGreaterThan(0);
    expect(Object.values(state.nodes).map((n) => n.status)).toEqual(['completed', 'completed', 'completed']);
    expect(edgeStatus(state, EDGE_PLAN)).toBe('done');
    expect(state.nodes.insight.output.payload.headline).toBeTruthy();
    expect(keyMetrics(state).length).toBeGreaterThan(0);
  });

  it('reads the number check of a finding, and none for runs recorded before it existed', () => {
    const state = buildRunState(RUN, recorded);
    expect(findingCheck(state, 0)).toBeNull();
    const checked = structuredClone(state);
    checked.nodes.insight.output.finding_checks = [{ finding: 0, checked: ['9.4'], unmatched: [] }];
    expect(findingCheck(checked, 0).checked).toEqual(['9.4']);
    expect(findingCheck(checked, 1)).toBeNull();
  });

  it('ignores an event it has already applied (reconnect)', () => {
    const state = buildRunState(RUN, recorded);
    expect(applyEvent(state, recorded[5])).toBe(state);
  });

  it('handles a rejection with feedback followed by a new attempt', () => {
    const base = buildRunState(RUN, upTo('awaiting_approval'));
    const seq = base.lastSeq;
    const rejected = applyEvent(base, {
      seq: seq + 1, event_type: 'approval_received', node_id: 'sql_analysis',
      payload: { approved: false, feedback: 'Only categories with 100+ reviews' }, created_at: 't',
    });
    expect(reviewStatus(rejected, 'sql_analysis')).toBe('rejected');
    const again = applyEvent(rejected, {
      seq: seq + 2, event_type: 'awaiting_approval', node_id: 'sql_analysis',
      payload: { attempt: 2, max_attempts: 3, queries: [] }, created_at: 't',
    });
    expect(openApproval(again).attempt).toBe(2);
    expect(again.approvals[0].decision.feedback).toBe('Only categories with 100+ reviews');
  });

  it('pauses for the plan first, and keeps it apart from the SQL approvals', () => {
    let state = buildRunState(RUN, upTo('node_started'));
    const plan = { objective: 'Late deliveries', steps: [{ step_id: 1, agent: 'sql_analysis', task: 'Rate' }] };
    state = applyEvent(state, {
      seq: state.lastSeq + 1, event_type: 'awaiting_approval', node_id: 'orchestrator',
      payload: { kind: 'plan_approval', attempt: 1, max_attempts: 3, plan, route: [], cannot_do: [] }, created_at: 't',
    });
    expect(state.status).toBe('awaiting_approval');
    expect(reviewStatus(state, 'orchestrator')).toBe('awaiting_approval');
    const approval = openApproval(state);
    expect(approval.kind).toBe('plan_approval');
    expect(approval.plan.steps[0].task).toBe('Rate');
    expect(sqlApprovals(state)).toEqual([]);

    state = applyEvent(state, {
      seq: state.lastSeq + 1, event_type: 'approval_received', node_id: 'orchestrator',
      payload: { approved: true, feedback: null }, created_at: 't',
    });
    expect(openApproval(state)).toBeNull();
    expect(reviewStatus(state, 'orchestrator')).toBe('completed');
  });

  it('marks the review as skipped when the node ends without asking', () => {
    const started = buildRunState(RUN, upTo('node_started', 2));
    const failed = applyEvent(started, {
      seq: started.lastSeq + 1, event_type: 'node_failed', node_id: 'sql_analysis',
      payload: { status: 'failed', error: 'No valid SQL after 3 attempts.' }, created_at: 't',
    });
    expect(reviewStatus(started, 'sql_analysis')).toBe('pending');
    expect(reviewStatus(failed, 'sql_analysis')).toBe('skipped');
  });

  it('marks a node skipped, and the edge into it never carries data', () => {
    const failed = buildRunState(RUN, upTo('node_started'));
    const seq = failed.lastSeq;
    const skipped = applyEvent(failed, {
      seq: seq + 1, event_type: 'node_skipped', node_id: 'sql_analysis',
      payload: { label: 'SQL & Data Analysis Agent', status: 'skipped', summary: 'The run ended before this step.' },
      created_at: 't',
    });
    expect(skipped.nodes.sql_analysis.status).toBe('skipped');
    expect(skipped.nodes.sql_analysis.summary).toBe('The run ended before this step.');
    expect(edgeStatus(skipped, EDGE_PLAN)).toBe('idle');
    expect(reviewStatus(skipped, 'sql_analysis')).toBe('skipped');
  });

  it('reads the quality report and what could not be done, and nothing for older runs', () => {
    const old = buildRunState(RUN, recorded);
    expect(qualityReport(old)).toBeNull();
    expect(capabilityGaps(old)).toEqual([]);

    const gap = { request: 'Forecast next month', kind: 'capability', reason: 'No forecasting tool yet.' };
    const report = { checks: [{ name: 'row_limit', dimension: 'completeness', status: 'pass', scope: 'q1', detail: '' }] };
    let state = initialRunState(RUN);
    state = applyEvent(state, {
      seq: 1, event_type: 'node_completed', node_id: 'orchestrator',
      payload: { status: 'completed', output: { capability_gaps: [gap] } }, created_at: 't',
    });
    state = applyEvent(state, {
      seq: 2, event_type: 'node_completed', node_id: 'data_quality',
      payload: { status: 'completed', output: { payload: report } }, created_at: 't',
    });
    expect(capabilityGaps(state)).toEqual([gap]);
    expect(qualityReport(state)).toEqual(report);
  });
});

describe('a question the data cannot answer', () => {
  const ended = (orchestrator) => ({ status: 'failed', nodes: { orchestrator } });
  it('is told apart from a failed run', () => {
    expect(isUnanswerable(ended({ status: 'failed', summary: UNANSWERABLE }))).toBe(true);
    expect(isUnanswerable(ended({ status: 'failed', summary: 'The agent crashed.' }))).toBe(false);
    expect(isUnanswerable(ended({ status: 'completed', summary: 'Plan with 2 steps.' }))).toBe(false);
    expect(isUnanswerable({ status: 'completed', nodes: {} })).toBe(false);
  });
});

describe('a run that continues another one', () => {
  it('shows the reused steps as done, with their input and approval', () => {
    const reused = { status: 'completed', summary: '2 queries', input: { objective: 'x' }, output: {}, reused_from: 1, approved: true };
    const state = buildRunState({ id: 'r', status: 'running' }, [
      { seq: 1, event_type: 'run_started', payload: {}, created_at: '2026-12-22T10:00:00Z' },
      { seq: 2, event_type: 'node_completed', node_id: 'sql_analysis', payload: reused, created_at: '2026-12-22T10:00:01Z' },
    ]);
    expect(state.nodes.sql_analysis).toMatchObject({ status: 'completed', reusedFrom: 1, input: { objective: 'x' } });
    expect(reviewStatus(state, 'sql_analysis')).toBe('completed');
  });
});
