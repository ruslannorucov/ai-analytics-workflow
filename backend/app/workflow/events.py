"""Event types of a run. Every event is stored in app.run_events (replay) and,
from Phase 5, streamed to the browser over SSE. The UI changes a node's state only
when one of these events says so."""

from enum import StrEnum


class EventType(StrEnum):
    RUN_STARTED = "run_started"
    NODE_STARTED = "node_started"
    NODE_COMPLETED = "node_completed"  # also for needs_review results
    NODE_FAILED = "node_failed"  # failed, rejected or cancelled
    NODE_SKIPPED = "node_skipped"  # not in the plan, or the run ended before it (M1)
    DATA_PASSED = "data_passed"  # an agent's output travels along an edge
    LOG = "log"  # what an agent is doing; includes every LLM call with its tokens
    AWAITING_APPROVAL = "awaiting_approval"  # the run is paused until a human decides
    APPROVAL_RECEIVED = "approval_received"
    CANCEL_REQUESTED = "cancel_requested"  # a person pressed Stop; the step in progress still has to end
    RUN_COMPLETED = "run_completed"  # the run ended, with its final status
