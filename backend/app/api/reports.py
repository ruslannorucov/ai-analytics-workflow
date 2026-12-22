"""A finished run's report: its charts (as people edited them) and its PDF file.

GET    /runs/{id}/report/charts       the charts the report shows, and the agents' original ones
PUT    /runs/{id}/report/charts       save an edit (a new version), checked against the stored rows
POST   /runs/{id}/report/charts/undo  back to the version before the newest one
DELETE /runs/{id}/report/charts       back to the charts the agents made
GET    /runs/{id}/report.{format}     the report as a file: pdf, pptx (PowerPoint) or xlsx (Excel),
                                      with the edited charts

Edits change how the results are shown, never the results (app/reports/edits.py).
They are stored in app.report_edits; the agents' outputs in app.run_steps stay as
they were. Reading stays open to demo visitors; editing needs the access code.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from app.datasets import UnknownDatasetError
from app.history import ReportEditConflictError, RunRepository
from app.reports import (
    EXPORT_FORMATS,
    ExportFormat,
    ReportContent,
    ReportEditError,
    ReportNotAvailableError,
    build_report_content,
    check_edit,
    export_report,
)

from .deps import DatasetsDep, RunRepositoryDep, require_access_code
from .schemas import ReportCharts, ReportChartsUpdate

router = APIRouter(prefix="/runs", tags=["reports"])

_EDIT_RESPONSES = {
    401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."},
    404: {"description": "No such run."},
    409: {"description": "The run has no report, or the report changed since base_version."},
}


@router.get("/{run_id}/report/charts", response_model=ReportCharts, responses=_EDIT_RESPONSES)
def get_report_charts(run_id: UUID, runs: RunRepositoryDep) -> ReportCharts:
    """The charts the report shows now, the agents' original charts and the edit version (0: none)."""
    return _charts(_content(runs, run_id))


@router.put(
    "/{run_id}/report/charts",
    response_model=ReportCharts,
    dependencies=[Depends(require_access_code)],
    responses={**_EDIT_RESPONSES, 422: {"description": "A chart cannot be drawn from the run's results."}},
)
def save_report_charts(run_id: UUID, body: ReportChartsUpdate, runs: RunRepositoryDep) -> ReportCharts:
    """Save the charts as a new version of the report.

    Every chart must be drawable from the run's stored query rows: the query and
    columns exist and y holds numbers. base_version is the version the edit started
    from; a newer save in the meantime answers 409, so no edit is lost silently.
    """
    content = _content(runs, run_id)
    try:
        charts = check_edit(body.charts, content.analysis.queries if content.analysis else [])
    except ReportEditError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        runs.add_report_edit(run_id, [c.model_dump(mode="json") for c in charts], body.source, body.base_version)
    except ReportEditConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return _charts(_content(runs, run_id))


@router.post(
    "/{run_id}/report/charts/undo",
    response_model=ReportCharts,
    dependencies=[Depends(require_access_code)],
    responses=_EDIT_RESPONSES,
)
def undo_report_charts(run_id: UUID, runs: RunRepositoryDep) -> ReportCharts:
    """Remove the newest saved version (nothing changes when the report has no edits)."""
    _content(runs, run_id)
    runs.undo_report_edit(run_id)
    return _charts(_content(runs, run_id))


@router.delete(
    "/{run_id}/report/charts",
    response_model=ReportCharts,
    dependencies=[Depends(require_access_code)],
    responses=_EDIT_RESPONSES,
)
def reset_report_charts(run_id: UUID, runs: RunRepositoryDep) -> ReportCharts:
    """Back to the report as the agents made it: every saved version is removed."""
    _content(runs, run_id)
    runs.reset_report_edits(run_id)
    return _charts(_content(runs, run_id))


@router.get(
    "/{run_id}/report.{export_format}",
    response_class=Response,
    responses={
        200: {"content": {media: {} for media in EXPORT_FORMATS.values()},
              "description": "The run's report as a PDF, PowerPoint or Excel file."},
        404: {"description": "No such run."},
        409: {"description": "The run has no report (still working, or it ended before the Insight Agent)."},
    },
)
def download_report(run_id: UUID, export_format: ExportFormat, runs: RunRepositoryDep,
                    datasets: DatasetsDep) -> Response:
    """The report as a file: pdf, pptx (native, editable charts) or xlsx (its data and native charts).

    Built from the recorded run history only: no LLM call, so it costs no tokens
    and stays open to visitors of the demo, like the rest of the history.
    """
    data, filename, media_type = export_report(_content(runs, run_id, datasets), export_format)
    return file_response(data, filename, media_type)


def file_response(data: bytes, filename: str, media_type: str) -> Response:
    return Response(content=data, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _content(runs: RunRepository, run_id: UUID, datasets=None) -> ReportContent:
    run = runs.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found.")
    name = _dataset_name(datasets, run.dataset) if datasets is not None else None
    try:
        return build_report_content(run, runs.list_steps(run_id), name, runs.latest_report_edit(run_id))
    except ReportNotAvailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


def _charts(content: ReportContent) -> ReportCharts:
    return ReportCharts(charts=content.charts, original=content.original_charts, version=content.edit_version)


def _dataset_name(datasets, dataset_id: str) -> str:
    try:
        return datasets.get(dataset_id).name
    except UnknownDatasetError:  # a removed upload or a dataset this server no longer offers
        return "Uploaded file (removed)" if dataset_id.startswith("file_") else dataset_id
