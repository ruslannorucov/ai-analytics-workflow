"""Analyses: what a user asks for, and the runs (calculations) that answer it.

An analysis starts from a brief: a question, or a few sentences of requirements.
POST /analyses records the analysis with its first run and starts that run at once;
the run first shows its plan for approval (awaiting_approval, kind plan_approval),
answered like the SQL approval with POST /runs/{run_id}/approval.

Every analysis has a chat (M1 PR 5): POST /analyses/{id}/messages asks the Analyst
Chat Agent. When new numbers are needed it starts a calculation, a new run of the
same analysis; GET /analyses/{id} returns every run in order.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.chat import AnalysisBusyError, OfferNotOpenError
from app.config import Settings
from app.datasets import DatasetCatalog, UnknownDatasetError
from app.history import RunNotFoundError, RunStillActiveError

from .deps import AnalystChatDep, DatasetsDep, RunExecutorDep, RunRepositoryDep, SettingsDep, require_access_code
from .schemas import AnalysisCreate, AnalysisCreated, AnalysisDetail, AnalysisList, MessageCreate, MessageList

router = APIRouter(prefix="/analyses", tags=["analyses"])


def check_request(text: str, model: str | None, dataset: str | None, settings: Settings,
                  datasets: DatasetCatalog) -> tuple[str, str, str]:
    """Validate a brief or question with its model and dataset; return them cleaned (or 422)."""
    text = text.strip()
    if len(text) < 3:
        raise HTTPException(status_code=422, detail="The question is empty.")
    if len(text) > settings.max_question_length:
        raise HTTPException(
            status_code=422, detail=f"The question is longer than {settings.max_question_length} characters."
        )
    model = model or settings.available_models[0]
    if model not in settings.available_models:
        raise HTTPException(
            status_code=422,
            detail=f"Model {model!r} is not available. Available: {', '.join(settings.available_models)}.",
        )
    try:
        dataset_id = datasets.get(dataset or datasets.default_id).id
    except UnknownDatasetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return text, model, dataset_id


@router.post(
    "",
    response_model=AnalysisCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_access_code)],
    responses={401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."}},
)
def create_analysis(
    body: AnalysisCreate, response: Response, settings: SettingsDep, datasets: DatasetsDep, runs: RunRepositoryDep,
    executor: RunExecutorDep,
) -> AnalysisCreated:
    """Record the analysis and start its first run. Follow the run at /runs/{run.id}/events."""
    brief, model, dataset = check_request(body.brief, body.model, body.dataset, settings, datasets)
    analysis, run = runs.create_analysis(brief=brief, model=model, dataset=dataset)
    executor.start(run.id)
    response.headers["Location"] = f"/analyses/{analysis.id}"
    return AnalysisCreated(**analysis.model_dump(), run=run)


@router.get("", response_model=AnalysisList)
def list_analyses(
    runs: RunRepositoryDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AnalysisList:
    """Most recently active analyses first, each with the status of its latest run."""
    return AnalysisList(items=runs.list_analyses(limit=limit, offset=offset), limit=limit, offset=offset)


@router.get("/{analysis_id}", response_model=AnalysisDetail)
def get_analysis(analysis_id: UUID, runs: RunRepositoryDep) -> AnalysisDetail:
    """The analysis with all its runs, oldest first."""
    analysis = runs.get_analysis(analysis_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.")
    return AnalysisDetail(**analysis.model_dump(), runs=runs.list_analysis_runs(analysis_id))


@router.delete(
    "/{analysis_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_access_code)],
    responses={
        401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."},
        404: {"description": "No such analysis."},
        409: {"description": "One of its runs has not finished yet."},
    },
)
def delete_analysis(analysis_id: UUID, runs: RunRepositoryDep) -> Response:
    """Remove an analysis and all its runs from the history (hidden, not erased, like DELETE /runs/{id})."""
    try:
        runs.hide_analysis(analysis_id)
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    except RunStillActiveError:
        raise HTTPException(status_code=409, detail="This analysis is still working. Wait until it ends.") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{analysis_id}/messages", response_model=MessageList)
def list_messages(analysis_id: UUID, runs: RunRepositoryDep) -> MessageList:
    """The chat of the analysis, oldest first."""
    if runs.get_analysis(analysis_id) is None:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.")
    return MessageList(items=runs.list_messages(analysis_id))


@router.post(
    "/{analysis_id}/messages",
    response_model=MessageList,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_access_code)],
    responses={
        401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."},
        404: {"description": "No such analysis."},
        409: {"description": "A run of the analysis is still working."},
    },
)
def post_message(analysis_id: UUID, body: MessageCreate, settings: SettingsDep, chat: AnalystChatDep) -> MessageList:
    """Ask the analyst. Returns your message and the answer (both recorded).

    The answer's kind says what happened: answer, clarification, offer (new numbers
    are needed: POST .../messages/{id}/accept starts the calculation), calculation (a
    new run started: follow it at /runs/{run_id}/events and approve its SQL),
    chart_edit (a report's charts changed: details.run_id and version, or
    details.error), new_analysis (a new analysis is suggested, with a ready brief in
    details) or error. run_id in the body: the tab open on screen.
    Takes a few seconds: one LLM call.
    """
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="The message is empty.")
    if len(text) > settings.max_question_length:
        raise HTTPException(
            status_code=422, detail=f"The message is longer than {settings.max_question_length} characters."
        )
    try:
        return MessageList(items=chat.reply(analysis_id, text, body.run_id))
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    except AnalysisBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post(
    "/{analysis_id}/messages/{message_id}/accept",
    response_model=MessageList,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_access_code)],
    responses={
        401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."},
        404: {"description": "No such analysis."},
        409: {"description": "A run of the analysis is still working, or the offer is not open any more."},
    },
)
def accept_offer(analysis_id: UUID, message_id: int, chat: AnalystChatDep) -> MessageList:
    """Start the calculation an offer proposed (the "Calculate" button). No LLM call.

    Returns your yes and the calculation answer; follow its run at /runs/{run_id}/events.
    """
    try:
        return MessageList(items=chat.accept_offer(analysis_id, message_id))
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    except (AnalysisBusyError, OfferNotOpenError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
