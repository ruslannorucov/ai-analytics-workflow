"""Live run events over Server-Sent Events (SSE): GET /runs/{id}/events.

The browser opens one long HTTP response with EventSource; the server writes an
event into it whenever the run moves:

    id: 7
    event: node_completed
    data: {"seq": 7, "event_type": "node_completed", "node_id": "orchestrator", "payload": {...}, ...}

Where the events come from: the RunRecorder writes every event to app.run_events
while the run executes in a worker thread. This endpoint reads that table and
sends what is new, every SSE_POLL_INTERVAL_SECONDS. The table is the single source
of truth, so one endpoint serves three cases the same way:

    live run       events arrive as the agents work
    finished run   all events at once, then the stream ends (replay)
    reconnect      the browser sends Last-Event-ID; only the missed events follow

The stream ends after run_completed. While nothing happens (for example while
the run waits for approval), FastAPI sends a ": ping" comment every 15 s so
proxies keep the connection open.
"""

from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.history import Run, RunEvent, RunRepository
from app.models.enums import FINAL_RUN_STATUSES
from app.workflow.events import EventType

from .deps import RunRepositoryDep, SettingsDep

router = APIRouter(prefix="/runs", tags=["runs"])

RECONNECT_DELAY_MS = 3000  # tells EventSource how long to wait before reconnecting
FINAL_EVENT_GRACE_POLLS = 4  # a finished run's run_completed is written just after its status


def existing_run(run_id: UUID, runs: RunRepositoryDep) -> Run:
    """A dependency, so that an unknown run gets a normal 404 before the stream starts."""
    run = runs.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found.")
    return run


@router.get(
    "/{run_id}/events",
    response_class=EventSourceResponse,
    responses={404: {"description": "No such run."}},
)
async def stream_run_events(
    run: Annotated[Run, Depends(existing_run)],
    runs: RunRepositoryDep,
    settings: SettingsDep,
    after: Annotated[int, Query(ge=0, description="Send only events with a larger seq.")] = 0,
    last_event_id: Annotated[str | None, Header(include_in_schema=False)] = None,
) -> AsyncIterator[ServerSentEvent]:
    """The events of a run, live, from the first one (or after `after` / Last-Event-ID) to run_completed."""
    last_seq = max(after, _parse_seq(last_event_id))
    yield ServerSentEvent(retry=RECONNECT_DELAY_MS)
    async for event in _follow(runs, run.id, last_seq, settings.sse_poll_interval_seconds):
        # seq is the event's id within the run; the table's own row id means nothing to the browser.
        data = event.model_dump(mode="json", exclude={"id"})
        yield ServerSentEvent(id=str(event.seq), event=event.event_type, data=data)


async def _follow(runs: RunRepository, run_id: UUID, last_seq: int, interval: float) -> AsyncIterator[RunEvent]:
    """Yield new events until run_completed, polling app.run_events."""
    grace = FINAL_EVENT_GRACE_POLLS
    while True:
        # The repository is synchronous: run it in a worker thread so the event loop stays free.
        events = await anyio.to_thread.run_sync(runs.list_events, run_id, last_seq)
        for event in events:
            yield event
            last_seq = event.seq
            if event.event_type == EventType.RUN_COMPLETED:
                return
        if not events:
            run = await anyio.to_thread.run_sync(runs.get_run, run_id)
            if run is None:
                return
            if run.status in FINAL_RUN_STATUSES:  # finished: run_completed is due, but don't wait forever
                grace -= 1
                if grace < 0:
                    return
        await anyio.sleep(interval)


def _parse_seq(value: str | None) -> int:
    """Last-Event-ID as a sequence number; anything else counts as "from the start"."""
    try:
        return max(0, int(value)) if value else 0
    except ValueError:
        return 0
