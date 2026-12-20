import { describe, expect, it } from 'vitest';

import recorded from '../test/completed-run.json';
import {
  applyEvent,
  buildRunState,
  edgeStatus,
  findingCheck,
  initialRunState,
  keyMetrics,
  openApproval,
  reviewStatus,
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

  it('marks the review as skipped when the node ends without asking', () => {
    const started = buildRunState(RUN, upTo('node_started', 2));
    const failed = applyEvent(started, {
      seq: started.lastSeq + 1, event_type: 'node_failed', node_id: 'sql_analysis',
      payload: { status: 'failed', error: 'No valid SQL after 3 attempts.' }, created_at: 't',
    });
    expect(reviewStatus(started, 'sql_analysis')).toBe('pending');
    expect(reviewStatus(failed, 'sql_analysis')).toBe('skipped');
  });
});
