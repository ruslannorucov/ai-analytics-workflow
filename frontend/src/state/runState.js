// Turns the events of one run into what the screen shows.
//
// This is the heart of "the UI reflects real execution": every state a node,
// edge or the run can be in is set here, and only by an event the backend
// recorded (app.run_events, streamed over SSE). Nothing is guessed from time.
//
// applyEvent is a pure function (state, event) -> new state, like a reducer.
// The same function serves a live run, a reconnect and a past run:
// a past run simply sends its recorded events again.

export const EVENT_TYPES = [
  'run_started',
  'node_started',
  'log',
  'awaiting_approval',
  'approval_received',
  'node_completed',
  'node_failed',
  'node_skipped',
  'data_passed',
  'cancel_requested',
  'run_completed',
];

export const FINAL_RUN_STATUSES = new Set(['completed', 'needs_review', 'failed', 'rejected', 'cancelled']);
const FINISHED_NODE_STATUSES = new Set(['completed', 'needs_review', 'failed', 'rejected', 'skipped', 'cancelled']);

/** The state before any event: built from the run record (GET /runs/{id}). */
export function initialRunState(run) {
  return {
    runId: run?.id ?? null,
    question: run?.question ?? '',
    model: run?.model ?? null,
    status: run ? (FINAL_RUN_STATUSES.has(run.status) ? 'running' : run.status) : 'pending',
    startedAt: null,
    finishedAt: null,
    lastSeq: 0,
    nodes: {}, // node id -> { status, attempt, input, output, summary, error, tokens, activity, startedAt, finishedAt }
    stopping: false, // someone pressed Stop and the step in progress has not ended yet
    reviews: {}, // node id -> 'awaiting' | 'approved' | 'rejected' | 'cancelled' (the node's human checkpoint)
    passed: {}, // edge id -> { label, summary, at }
    approvals: [], // every approval request (plan, SQL), with the decision once it arrives
    logs: [],
    result: null, // payload of run_completed
  };
}

export function applyEvent(state, event) {
  if (event.seq <= state.lastSeq) return state; // already applied (reconnect, duplicate)
  const { node_id: nodeId, payload = {}, created_at: at } = event;
  const next = { ...state, lastSeq: event.seq };
  const updateNode = (changes) => {
    next.nodes = { ...state.nodes, [nodeId]: { ...state.nodes[nodeId], ...changes } };
  };

  switch (event.event_type) {
    case 'run_started':
      next.status = 'running';
      next.startedAt = at;
      next.question = payload.question ?? state.question;
      next.model = payload.model ?? state.model;
      break;

    case 'node_started':
      updateNode({
        status: 'running',
        label: payload.label,
        attempt: payload.attempt,
        input: payload.input,
        startedAt: at,
        finishedAt: null,
        activity: null,
      });
      break;

    case 'log':
      next.logs = [...state.logs, { seq: event.seq, at, nodeId, level: payload.level, message: payload.message }];
      if (nodeId) updateNode({ activity: payload.message });
      break;

    case 'awaiting_approval':
      next.status = 'awaiting_approval';
      updateNode({ status: 'awaiting_approval', activity: 'Waiting for your review' });
      next.reviews = { ...state.reviews, [nodeId]: 'awaiting' };
      next.approvals = [
        ...state.approvals,
        {
          seq: event.seq,
          at,
          nodeId,
          kind: payload.kind ?? 'sql_approval', // plan_approval | sql_approval
          attempt: payload.attempt,
          maxAttempts: payload.max_attempts,
          plan: payload.plan ?? null,
          cannotDo: payload.cannot_do ?? [],
          approach: payload.approach,
          validation: payload.validation,
          queries: payload.queries ?? [],
          decision: null,
        },
      ];
      break;

    case 'approval_received': {
      next.status = 'running';
      updateNode({ status: 'running' });
      next.reviews = { ...state.reviews, [nodeId]: payload.approved ? 'approved' : 'rejected' };
      const approvals = [...state.approvals];
      const open = approvals.findLastIndex((a) => a.nodeId === nodeId && !a.decision);
      if (open >= 0) {
        approvals[open] = { ...approvals[open], decision: { approved: payload.approved, feedback: payload.feedback, at } };
      }
      next.approvals = approvals;
      break;
    }

    case 'node_completed':
    case 'node_failed':
      updateNode({
        ...(payload.reused_from != null && {
          label: payload.label,
          input: payload.input,
          reusedFrom: payload.reused_from, // finished in that earlier calculation, not run again
        }),
        status: payload.status,
        summary: payload.summary,
        error: payload.error,
        tokens: payload.tokens,
        output: payload.output,
        finishedAt: at,
      });
      if (payload.status === 'cancelled' && state.reviews[nodeId] === 'awaiting') {
        next.reviews = { ...state.reviews, [nodeId]: 'cancelled' }; // stopped instead of answered
      }
      if (payload.reused_from != null && payload.approved) next.reviews = { ...state.reviews, [nodeId]: 'approved' };
      break;

    case 'cancel_requested':
      next.stopping = true;
      break;

    case 'node_skipped': // not in this run's plan, or the run ended before it
      updateNode({ status: 'skipped', label: payload.label, summary: payload.summary, finishedAt: at });
      break;

    case 'data_passed':
      next.passed = { ...state.passed, [payload.edge_id]: { label: payload.label, summary: payload.summary, at } };
      break;

    case 'run_completed':
      next.status = payload.status;
      next.stopping = false;
      next.result = payload;
      next.finishedAt = at;
      break;

    default:
      return next; // an event type this UI does not know yet: keep going
  }
  return next;
}

export function buildRunState(run, events) {
  return events.reduce(applyEvent, initialRunState(run));
}

// -- selectors: questions the components ask about the state ------------------------------

/** Runs that ended without a result: the backend lets them run again. */
const NO_RESULT_STATUSES = new Set(['failed', 'cancelled', 'rejected']);
export const endedWithoutResult = (status) => NO_RESULT_STATUSES.has(status);

export const isFinished = (state) => FINAL_RUN_STATUSES.has(state.status);

export function nodeStatus(state, nodeId) {
  return state.nodes[nodeId]?.status ?? 'pending';
}

/** State of a node's human checkpoint, in the same vocabulary as node states. */
export function reviewStatus(state, nodeId) {
  const review = state.reviews[nodeId];
  if (review === 'awaiting') return 'awaiting_approval';
  if (review === 'approved') return 'completed';
  if (review === 'rejected' || review === 'cancelled') return review;
  // The node ended without asking (approval switched off, or it failed before): nothing to review.
  return FINISHED_NODE_STATUSES.has(nodeStatus(state, nodeId)) ? 'skipped' : 'pending';
}

/**
 * An edge carries data once data_passed was recorded for it:
 * - 'flowing' while its target works with the data,
 * - 'done' once the target has finished,
 * - 'idle' before anything passed.
 */
export function edgeStatus(state, edge) {
  if (!state.passed[edge.id]) return 'idle';
  return FINISHED_NODE_STATUSES.has(nodeStatus(state, edge.target)) ? 'done' : 'flowing';
}

export function reviewEdgeStatus(state, nodeId) {
  const review = state.reviews[nodeId];
  if (review === 'awaiting') return 'flowing';
  return review ? 'done' : 'idle';
}

/** The node that works right now (running or waiting for a person), or null. */
export function activeNodeId(state) {
  const entry = Object.entries(state.nodes).find(([, n]) => n.status === 'running' || n.status === 'awaiting_approval');
  return entry ? entry[0] : null;
}

/** The approval request a person can answer now, or null. */
export function openApproval(state) {
  if (state.status !== 'awaiting_approval') return null;
  const last = state.approvals[state.approvals.length - 1];
  return last && !last.decision ? last : null;
}

/** The SQL approval requests only (the SQL tab and the SQL review checkpoint). */
export const sqlApprovals = (state) => state.approvals.filter((a) => a.kind !== 'plan_approval');

export const insightReport = (state) => state.nodes.insight?.output?.payload ?? null;
export const analysisResult = (state) => state.nodes.sql_analysis?.output?.payload ?? null;
/** The Data Quality Agent's report, or null (runs from before the agent, or it did not run). */
/** The Orchestrator's plan (null before it plans, or when it could not). */
export const analysisPlan = (state) => state.nodes.orchestrator?.output?.payload ?? null;
export const qualityReport = (state) => state.nodes.data_quality?.output?.payload ?? null;
/** What the Orchestrator said the platform cannot do for this question (the "I can't do this" log). */
export const capabilityGaps = (state) => state.nodes.orchestrator?.output?.capability_gaps ?? [];

/** Our code's check of the numbers in verified finding `index` (null for runs from before the check). */
export const findingCheck = (state, index) =>
  state.nodes.insight?.output?.finding_checks?.find((check) => check.finding === index) ?? null;

/** Metrics a verified finding cites as evidence: the numbers behind the answer. */
export function keyMetrics(state, max = 4) {
  const report = insightReport(state);
  const analysis = analysisResult(state);
  if (!report || !analysis) return [];
  const byName = new Map(analysis.metrics.map((m) => [m.name.toLowerCase(), m]));
  const cited = [];
  for (const finding of report.verified_findings) {
    for (const item of finding.evidence) {
      const metric = byName.get(item.trim().toLowerCase());
      if (metric && !cited.includes(metric)) cited.push(metric);
    }
  }
  return cited.slice(0, max);
}

/** The Orchestrator's summary when the data cannot answer the question (backend: orchestrator.UNANSWERABLE). */
export const UNANSWERABLE = 'The question cannot be answered with the approved data.';

/**
 * The run ended because its plan said the data cannot answer it (e.g. a person looked up by a
 * masked name). Recorded as failed, but shown as an answer: "Not possible", not a red error.
 */
export const isUnanswerable = (state) =>
  state.status === 'failed' && state.nodes.orchestrator?.status === 'failed' &&
  state.nodes.orchestrator?.summary === UNANSWERABLE;

