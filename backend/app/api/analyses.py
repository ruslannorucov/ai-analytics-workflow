"""Analyses: what a user asks for, and the runs (calculations) that answer it.

An analysis starts from a brief: a question, or a few sentences of requirements.
POST /analyses records the analysis with its first run and starts that run at once;
the run first shows its plan for approval (awaiting_approval, kind plan_approval),
answered like the SQL approval with POST /runs/{run_id}/approval.

Every analysis has a chat (M1 PR 5): POST /analyses/{id}/messages asks the Analyst
Chat Agent. When new numbers are needed it starts a calculation, a new run of the
same analysis; GET /analyses/{id} returns every run in order.

With two or more results, the Report Agent combines them into a final report
(POST /analyses/{id}/final-report, or "combine everything" in the chat); GET returns
the newest version with one section per result.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.audit import Entry
from app.chat import AnalysisBusyError, EditNotPossibleError, NotEnoughResultsError, OfferNotOpenError, RetryNotPossibleError
from app.chat.context import load_calculations
from app.chat.final_report import build_final_content, sections_of
from app.config import Settings
from app.datasets import DatasetCatalog, UnknownDatasetError
from app.history import Analysis, AnalysisMessage, DashboardNotFoundError, Run, RunNotFoundError, RunStillActiveError
from app.reports import EXPORT_FORMATS, ExportFormat, export_final

from .deps import (
    NEEDS_MEMBER,
    ActivityDep,
    AnalystChatDep,
    DatasetsDep,
    RunExecutorDep,
    RunRepositoryDep,
    SettingsDep,
    require_member,
)
from .reports import file_response
from .schemas import (
    AnalysisCreate,
    AnalysisCreated,
    AnalysisDetail,
    AnalysisList,
    AnalysisUpdate,
    BriefUpdate,
    FinalReportSection,
    FinalReportView,
    MessageCreate,
    MessageList,
    MessageRetry,
)

router = APIRouter(prefix="/analyses", tags=["analyses"])


def check_text_length(text: str, settings: Settings) -> str:
    """A brief or question without outer whitespace (or 422)."""
    text = text.strip()
    if len(text) < 3:
        raise HTTPException(status_code=422, detail="The question is empty.")
    if len(text) > settings.max_question_length:
        raise HTTPException(
            status_code=422, detail=f"The question is longer than {settings.max_question_length} characters."
        )
    return text


def check_message(text: str, settings: Settings) -> str:
    """A chat message without outer whitespace (or 422)."""
    text = text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="The message is empty.")
    if len(text) > settings.max_question_length:
        raise HTTPException(
            status_code=422, detail=f"The message is longer than {settings.max_question_length} characters."
        )
    return text


def answered(entry: Entry, messages: list[AnalysisMessage]) -> MessageList:
    """The answer of a chat, and what it started for the activity log."""
    answer = messages[-1]
    details = answer.details or {}
    entry.add(answer=answer.kind.replace("_", " "))
    if answer.kind == "calculation" or details.get("analysis_id"):  # it runs: a calculation, or a new analysis
        entry.add(started=details.get("task") or details.get("brief"))
    return MessageList(items=messages)


def check_request(text: str, model: str | None, dataset: str | None, settings: Settings,
                  datasets: DatasetCatalog) -> tuple[str, str, str]:
    """Validate a brief or question with its model and dataset; return them cleaned (or 422)."""
    text = check_text_length(text, settings)
    model = model or settings.available_models[0]
    if model not in settings.available_models:
        raise HTTPException(
            status_code=422,
            detail=f"Model {model!r} is not available. Available: {', '.join(settings.available_models)}.",
        )
    try:
        dataset_id = datasets.choose(dataset).id
    except UnknownDatasetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return text, model, dataset_id


@router.post(
    "",
    response_model=AnalysisCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_member)],
    responses={**NEEDS_MEMBER,
               404: {"description": "No such dashboard (dashboard_id)."}},
)
def create_analysis(
    body: AnalysisCreate, response: Response, settings: SettingsDep, datasets: DatasetsDep, runs: RunRepositoryDep,
    executor: RunExecutorDep, entry: ActivityDep,
) -> AnalysisCreated:
    """Record the analysis and start its first run. Follow the run at /runs/{run.id}/events."""
    brief, model, dataset = check_request(body.brief, body.model, body.dataset, settings, datasets)
    if body.dashboard_id is not None:
        try:
            runs.get_dashboard(body.dashboard_id)
        except DashboardNotFoundError:
            raise HTTPException(status_code=404, detail="The dashboard of this analysis was deleted.") from None
    analysis, run = runs.create_analysis(brief=brief, model=model, dataset=dataset, for_dashboard_id=body.dashboard_id)
    entry.about("analysis", analysis.id)
    entry.add(question=brief)
    executor.start(run.id)
    response.headers["Location"] = f"/analyses/{analysis.id}"
    return AnalysisCreated(**analysis.model_dump(), run=run)


@router.get("", response_model=AnalysisList)
def list_analyses(
    runs: RunRepositoryDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AnalysisList:
    """Most recently active analyses first, each with the status of its main result."""
    return AnalysisList(items=runs.list_analyses(limit=limit, offset=offset), limit=limit, offset=offset)


@router.get("/{analysis_id}", response_model=AnalysisDetail)
def get_analysis(analysis_id: UUID, runs: RunRepositoryDep) -> AnalysisDetail:
    """The analysis with all its runs, oldest first, and the dashboards that show a result of it."""
    analysis = runs.get_analysis(analysis_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.")
    return AnalysisDetail(**analysis.model_dump(), runs=runs.list_analysis_runs(analysis_id),
                          dashboards=runs.dashboards_with(analysis_id))


@router.patch(
    "/{analysis_id}",
    response_model=Analysis,
    dependencies=[Depends(require_member)],
    responses={
        **NEEDS_MEMBER,
        404: {"description": "No such analysis."},
    },
)
def rename_analysis(analysis_id: UUID, body: AnalysisUpdate, runs: RunRepositoryDep,
                    entry: ActivityDep) -> Analysis:
    """Give the analysis another name in the list."""
    title = " ".join(body.title.split())
    if not title:
        raise HTTPException(status_code=422, detail="The name is empty.")
    try:
        before = runs.get_analysis(analysis_id)
        renamed = runs.rename_analysis(analysis_id, title)
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    entry.add(old_name=before.title if before else None)
    return renamed


@router.put(
    "/{analysis_id}/brief",
    response_model=Run,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_member)],
    responses={
        **NEEDS_MEMBER,
        404: {"description": "No such analysis."},
        409: {"description": "A run of the analysis is still working."},
    },
)
def change_brief(analysis_id: UUID, body: BriefUpdate, response: Response, settings: SettingsDep,
                 chat: AnalystChatDep, entry: ActivityDep) -> Run:
    """Change the brief and plan again: returns the new run, which waits for the plan approval as usual.

    The earlier runs stay in the analysis with the question they answered.
    """
    brief = check_text_length(body.brief, settings)
    try:
        run = chat.change_brief(analysis_id, brief)
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    except AnalysisBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    entry.add(question=brief)
    response.headers["Location"] = f"/runs/{run.id}"
    return run


@router.delete(
    "/{analysis_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_member)],
    responses={
        **NEEDS_MEMBER,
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
    dependencies=[Depends(require_member)],
    responses={
        **NEEDS_MEMBER,
        404: {"description": "No such analysis."},
        409: {"description": "A run of the analysis is still working, or edit_of is not your newest question."},
    },
)
def post_message(analysis_id: UUID, body: MessageCreate, settings: SettingsDep, chat: AnalystChatDep,
                 entry: ActivityDep) -> MessageList:
    """Ask the analyst. Returns your message and the answer (both recorded).

    The answer's kind says what happened: answer, clarification, offer (new numbers
    are needed: POST .../messages/{id}/accept starts the calculation), calculation (a
    new run started: follow it at /runs/{run_id}/events and approve its SQL),
    chart_edit (a report's charts changed: details.run_id and version, or
    details.error), new_analysis (a new analysis is suggested, with a ready brief in
    details) or error. run_id in the body: the tab open on screen. edit_of: this text
    replaces your newest question; the old one stays recorded, marked as replaced.
    Takes a few seconds: one LLM call.
    """
    text = check_message(body.text, settings)
    entry.add(question=text)
    try:
        return answered(entry, chat.reply(analysis_id, text, body.run_id, body.edit_of))
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    except (AnalysisBusyError, EditNotPossibleError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post(
    "/{analysis_id}/messages/{message_id}/accept",
    response_model=MessageList,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_member)],
    responses={
        **NEEDS_MEMBER,
        404: {"description": "No such analysis."},
        409: {"description": "A run of the analysis is still working, or the offer is not open any more."},
    },
)
def accept_offer(analysis_id: UUID, message_id: int, chat: AnalystChatDep, entry: ActivityDep) -> MessageList:
    """Start the calculation an offer proposed (the "Calculate" button). No LLM call.

    Returns your yes and the calculation answer; follow its run at /runs/{run_id}/events.
    """
    try:
        return answered(entry, chat.accept_offer(analysis_id, message_id))
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    except (AnalysisBusyError, OfferNotOpenError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post(
    "/{analysis_id}/messages/{message_id}/retry",
    response_model=MessageList,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_member)],
    responses={
        **NEEDS_MEMBER,
        404: {"description": "No such analysis."},
        409: {"description": "A run of the analysis is still working, or the message is not the newest error."},
    },
)
def retry_message(analysis_id: UUID, message_id: int, body: MessageRetry, chat: AnalystChatDep,
                  entry: ActivityDep) -> MessageList:
    """Answer the question behind an error message again (the "Try again" button).

    The question is not recorded a second time: only the new answer is returned.
    """
    try:
        return answered(entry, [chat.retry_message(analysis_id, message_id, body.run_id)])
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    except (AnalysisBusyError, RetryNotPossibleError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get(
    "/{analysis_id}/final-report",
    response_model=FinalReportView,
    responses={404: {"description": "No such analysis, or its results were never combined."}},
)
def get_final_report(analysis_id: UUID, runs: RunRepositoryDep) -> FinalReportView:
    """The newest final report: the Report Agent's text and each result's report as it is now."""
    final = runs.latest_final_report(analysis_id)
    if final is None:
        raise HTTPException(status_code=404, detail="This analysis has no final report yet.")
    calculations = load_calculations(runs, runs.list_analysis_runs(analysis_id))
    sections, newer = sections_of(calculations, final.run_ids)
    return FinalReportView(
        version=final.version, created_at=final.created_at, source=final.source, model=final.model,
        content=final.content, new_results=[c.run.id for c in newer],
        sections=[
            FinalReportSection(
                run_id=c.run.id, seq=c.run.seq, question=c.run.question, status=c.run.status.value,
                report=c.report.model_dump(mode="json"),
                analysis=c.result.model_dump(mode="json") if c.result else None,
                plan=c.plan.model_dump(mode="json") if c.plan else None,
                quality=c.quality.model_dump(mode="json") if c.quality else None,
            )
            for c in sections
        ],
    )


@router.get(
    "/{analysis_id}/final-report.{export_format}",
    response_class=Response,
    responses={
        200: {"content": {media: {} for media in EXPORT_FORMATS.values()},
              "description": "The final report as a PDF, PowerPoint or Excel file."},
        404: {"description": "No such analysis, or its results were never combined."},
    },
)
def download_final_report(analysis_id: UUID, export_format: ExportFormat, runs: RunRepositoryDep,
                          datasets: DatasetsDep, entry: ActivityDep) -> Response:
    """The newest final report as a file, each result as it is now (with edited charts). No LLM call."""
    analysis = runs.get_analysis(analysis_id)
    final = runs.latest_final_report(analysis_id) if analysis else None
    if final is None:
        raise HTTPException(status_code=404, detail="This analysis has no final report yet.")
    entry.add(format=export_format, report="final report")
    content = build_final_content(runs, analysis, final, datasets.name_of(analysis.dataset))
    return file_response(*export_final(content, export_format))


@router.post(
    "/{analysis_id}/final-report",
    response_model=MessageList,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_member)],
    responses={
        **NEEDS_MEMBER,
        404: {"description": "No such analysis."},
        409: {"description": "A run of the analysis is still working, or it has fewer than two results."},
    },
)
def combine_results(analysis_id: UUID, chat: AnalystChatDep) -> MessageList:
    """The "Combine results" button: the Report Agent writes a new version of the final report.

    One LLM call, a few seconds. Returns the request and the answer as chat messages;
    a final_report answer has the new version in details (read it with GET).
    """
    try:
        return MessageList(items=chat.combine(analysis_id))
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Analysis {analysis_id} not found.") from None
    except (AnalysisBusyError, NotEnoughResultsError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
