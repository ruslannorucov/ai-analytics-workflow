"""Uploaded Excel/CSV files (M1 Excel Agent): each one becomes a dataset of its own.

    POST   /uploads?filename=Sales.xlsx[&name=...]   body: the file's bytes
    GET    /uploads                                  the files, newest first
    GET    /uploads/{id}                             one file with its profile
    DELETE /uploads/{id}                             remove it from the list

The file is read, its personal data is masked and its sheets are stored as
tables (app/uploads/store.py); the original file is not kept. An analysis about
it names its id as the dataset: POST /analyses {"brief": ..., "dataset": "file_..."}.

The body is the raw file (Content-Type application/octet-stream), not a
multipart form: one file per request needs no form parser, and the browser
sends a File object as it is.
"""

import logging
import secrets
from pathlib import PurePath

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from starlette.concurrency import run_in_threadpool

from app.history import RunNotFoundError, Upload
from app.uploads import FileReadError, prepare_upload

from .deps import NEEDS_MEMBER, ActivityDep, DatasetsDep, RunRepositoryDep, SettingsDep, require_member
from .schemas import UploadList

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/uploads", tags=["uploads"])


@router.post(
    "",
    response_model=Upload,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_member)],
    responses={
        **NEEDS_MEMBER,
        413: {"description": "The file is larger than UPLOAD_MAX_BYTES."},
        422: {"description": "The file cannot be read as tables (the reason is in detail)."},
    },
)
async def create_upload(
    request: Request,
    settings: SettingsDep,
    runs: RunRepositoryDep,
    response: Response,
    entry: ActivityDep,
    filename: str = Query(min_length=1, max_length=200, description="The file's name, e.g. Sales 2026.xlsx."),
    name: str | None = Query(default=None, max_length=60, description="A name for the dataset. Empty = the file name."),
) -> Upload:
    """Read, mask and store an Excel (.xlsx) or CSV file. Returns what it holds and what was masked."""
    limit = settings.upload_max_bytes
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise _too_large(limit)
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > limit:
            raise _too_large(limit)
    if not content:
        raise HTTPException(status_code=422, detail="The file is empty.")

    filename = PurePath(filename.replace("\\", "/")).name.strip() or "file"
    try:
        prepared = await run_in_threadpool(prepare_upload, filename, bytes(content))
    except FileReadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    upload_id = f"file_{secrets.token_hex(6)}"
    title = (name or "").strip() or PurePath(filename).stem.strip() or filename
    upload = await run_in_threadpool(
        runs.create_upload, upload_id, title[:60], filename, len(content), prepared.profile, prepared.data
    )
    masked = len(prepared.profile["masked"])
    logger.info("Upload %s stored: %d table(s), %d masked column(s), %d bytes", upload_id,
                len(prepared.profile["tables"]), masked, len(prepared.data))
    entry.about("file", upload_id)
    entry.add(size_bytes=len(content), tables=len(prepared.profile["tables"]), masked_columns=masked)
    response.headers["Location"] = f"/uploads/{upload_id}"
    return upload


@router.get("", response_model=UploadList)
def list_uploads(runs: RunRepositoryDep, limit: int = Query(default=50, ge=1, le=100)) -> UploadList:
    """Uploaded files, newest first."""
    return UploadList(items=runs.list_uploads(limit))


@router.get("/{upload_id}", response_model=Upload)
def get_upload(upload_id: str, runs: RunRepositoryDep) -> Upload:
    upload = runs.get_upload(upload_id)
    if upload is None:
        raise HTTPException(status_code=404, detail=f"Upload {upload_id} not found.")
    return upload


@router.delete("/{upload_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_member)])
def delete_upload(upload_id: str, runs: RunRepositoryDep, datasets: DatasetsDep) -> Response:
    """Remove the file from the list. Analyses about it keep their results but cannot calculate again."""
    try:
        runs.hide_upload(upload_id)
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"Upload {upload_id} not found.") from None
    datasets.forget(upload_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _too_large(limit: int) -> HTTPException:
    return HTTPException(status_code=413, detail=f"The file is larger than {limit // (1024 * 1024)} MB.")
