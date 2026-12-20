"""Runs: submit an analytical question, answer the SQL approval, read run history.

POST /runs records the run and hands it to the RunExecutor, which executes it in
a background thread; the response comes back at once with status "pending".
The browser then follows the run live with GET /runs/{id}/events (events.py)
and answers the SQL approval with POST /runs/{id}/approval. A finished run's
report downloads as a PDF from GET /runs/{id}/report.pdf.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.agents import ApprovalDecision
from app.datasets import UnknownDatasetError
from app.history import Run, RunStillActiveError
from app.models.enums import RunStatus
from app.reports import ReportNotAvailableError, build_report_content, render_report_pdf, report_filename
from app.workflow.runner import RunNotResumableError

from .deps import DatasetsDep, RunExecutorDep, RunRepositoryDep, SettingsDep, require_access_code
from .schemas import RunCreate, RunDetail, RunList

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
    """Record the run and start it in the background. Follow it at /runs/{id}/events."""
    question = body.question.strip()
    if len(question) < 3:
        raise HTTPException(status_code=422, detail="The question is empty.")
    if len(question) > settings.max_question_length:
        raise HTTPException(
            status_code=422, detail=f"The question is longer than {settings.max_question_length} characters."
        )
    model = body.model or settings.available_models[0]
    if model not in settings.available_models:
        raise HTTPException(
            status_code=422,
            detail=f"Model {model!r} is not available. Available: {', '.join(settings.available_models)}.",
        )
    try:
        dataset = datasets.get(body.dataset or datasets.default_id).id
    except UnknownDatasetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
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


@router.get(
    "/{run_id}/report.pdf",
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The run's report as a PDF file."},
        404: {"description": "No such run."},
        409: {"description": "The run has no report (still working, or it ended before the Insight Agent)."},
    },
)
def download_report_pdf(run_id: UUID, runs: RunRepositoryDep) -> Response:
    """The Insight Agent's report, with the plan, SQL and metrics behind it, as a PDF file.

    Built from the recorded run history only: no LLM call, so it costs no tokens
    and stays open to visitors of the demo, like the rest of the history.
    """
    run = runs.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found.")
    try:
        content = build_report_content(run, runs.list_steps(run_id))
    except ReportNotAvailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return Response(
        content=render_report_pdf(content),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{report_filename(content)}"'},
    )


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
    """Answer the SQL approval request of a paused run.

    - approved=true: the SQL runs and the workflow continues.
    - approved=false with feedback: the agent writes new SQL using the feedback.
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
