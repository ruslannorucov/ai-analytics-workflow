"""Runs: submit an analytical question and read run history.

Phase 3 records the run with status "pending". The agents that pick it up and
execute it arrive in Phase 4, the live events in Phase 5.
"""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.history import Run

from .deps import RunRepositoryDep, SettingsDep
from .schemas import RunCreate, RunDetail, RunList

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post("", response_model=Run, status_code=status.HTTP_201_CREATED)
def create_run(body: RunCreate, response: Response, settings: SettingsDep, runs: RunRepositoryDep) -> Run:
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
    run = runs.create_run(question=question, model=model)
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
