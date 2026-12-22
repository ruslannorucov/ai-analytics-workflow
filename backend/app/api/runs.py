"""Runs: submit an analytical question, answer an approval, stop it, run it again, read run history.

POST /runs records the run and hands it to the RunExecutor, which executes it in
a background thread; the response comes back at once with status "pending".
The browser then follows the run live with GET /runs/{id}/events (events.py)
and answers the plan and SQL approvals with POST /runs/{id}/approval. A finished run's
report, its chart edits and its PDF are in reports.py.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.agents import ApprovalDecision
from app.chat import AnalysisBusyError, RetryNotPossibleError
from app.history import Run, RunStillActiveError
from app.models.enums import RunStatus
from app.workflow.runner import RunNotCancellableError, RunNotResumableError

from .analyses import check_request
from .deps import AnalystChatDep, DatasetsDep, RunExecutorDep, RunRepositoryDep, SettingsDep, require_access_code
from .schemas import RunCreate, RunDetail, RunList, RunRetry

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post(
    "",
    response_model=Run,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_access_code)],
    responses={401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."}},
)
def create_run(
    body: RunCreate, response: Response, settings: SettingsDep, datasets: DatasetsDep, runs: RunRepositoryDep,
    executor: RunExecutorDep,
) -> Run:
    """Record the run and start it in the background. Follow it at /runs/{id}/events.

    The run gets an analysis of its own, with the question as the brief (same as POST /analyses).
    """
    question, model, dataset = check_request(body.question, body.model, body.dataset, settings, datasets)
    run = runs.create_run(question=question, model=model, dataset=dataset)
    executor.start(run.id)
    response.headers["Location"] = f"/runs/{run.id}"
    return run


@router.get("", response_model=RunList)
def list_runs(
    runs: RunRepositoryDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> RunList:
    """Most recent runs first."""
    return RunList(items=runs.list_runs(limit=limit, offset=offset), limit=limit, offset=offset)


@router.get("/{run_id}", response_model=RunDetail)
def get_run(run_id: UUID, runs: RunRepositoryDep) -> RunDetail:
    run = runs.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found.")
    return RunDetail(**run.model_dump(), steps=runs.list_steps(run_id))


@router.post(
    "/{run_id}/approval",
    response_model=Run,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_access_code)],
    responses={
        401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."},
        404: {"description": "No such run."},
        409: {"description": "The run is not waiting for approval."},
    },
)
def submit_approval(run_id: UUID, decision: ApprovalDecision, runs: RunRepositoryDep, executor: RunExecutorDep) -> Run:
    """Answer the approval request of a paused run: its plan, or its SQL.

    - approved=true: the plan starts, or the SQL runs, and the workflow continues.
    - approved=false with feedback: the Orchestrator plans again, or the SQL Agent
      writes new SQL, using the feedback.
    - approved=false without feedback: the run ends as rejected.

    202 Accepted: the decision is recorded and the run continues in the background;
    its events show what happens next.
    """
    run = runs.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found.")
    if run.status is not RunStatus.AWAITING_APPROVAL:
        raise HTTPException(status_code=409, detail=f"Run {run_id} is {run.status.value}, not awaiting approval.")
    try:
        executor.submit_decision(run_id, decision)
    except RunNotResumableError:
        # Another decision was accepted a moment earlier, or the run waits in a server process that stopped.
        raise HTTPException(
            status_code=409, detail=f"Run {run_id} cannot take a decision now (already answered or no longer active)."
        ) from None
    return runs.get_run(run_id)


@router.post(
    "/{run_id}/cancel",
    response_model=Run,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_access_code)],
    responses={
        401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."},
        404: {"description": "No such run."},
        409: {"description": "The run has already ended."},
    },
)
def cancel_run(run_id: UUID, runs: RunRepositoryDep, executor: RunExecutorDep) -> Run:
    """Stop a run. Asking twice is fine.

    A queued run, or one that waits for approval, is cancelled in the answer. A working
    run is still "running" in it and ends a moment later (run_completed says "cancelled"):
    its SQL query is interrupted, an LLM call in flight is abandoned (its tokens count).
    """
    run = runs.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found.")
    try:
        executor.cancel(run_id)
    except RunNotCancellableError:
        raise HTTPException(status_code=409, detail="This run has already ended.") from None
    return runs.get_run(run_id)


@router.post(
    "/{run_id}/retry",
    response_model=Run,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_access_code)],
    responses={
        401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."},
        404: {"description": "No such run."},
        409: {"description": "A run of the analysis is still working, or the run cannot continue at its failed step."},
    },
)
def retry_run(run_id: UUID, response: Response, chat: AnalystChatDep, body: RunRetry | None = None) -> Run:
    """Run an ended run again: a new run of the same analysis with the same task.

    The old run stays in the history with its result. The new one asks for the same approvals. With
    from_failed_step it reuses the steps that finished and starts at the one that did not
    (409 when that is not possible any more).
    """
    try:
        run = chat.retry_run(run_id, from_failed_step=bool(body and body.from_failed_step))
    except (AnalysisBusyError, RetryNotPossibleError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    response.headers["Location"] = f"/runs/{run.id}"
    return run


@router.delete(
    "/{run_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_access_code)],
    responses={
        401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."},
        404: {"description": "No such run."},
        409: {"description": "The run has not finished yet."},
    },
)
def delete_run(run_id: UUID, runs: RunRepositoryDep) -> Response:
    """Remove a finished run from the history.

    The run is hidden, not erased: it disappears from the list, its detail and its
    events, but still counts toward the daily token budget.
    """
    try:
        runs.hide_run(run_id)
    except RunStillActiveError:
        raise HTTPException(status_code=409, detail="This run is still working. Wait until it ends.") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)

