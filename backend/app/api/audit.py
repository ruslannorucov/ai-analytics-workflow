"""The activity log, for owners only (main.py): who did what, and when.

GET /audit               the newest entries, filtered by time, person, kind of action or a word
GET /audit/export.xlsx   the same entries as an Excel file

There is no route that changes or removes an entry, and the database would refuse it
(migration 030). Reading and exporting the log are actions too, so they are in it.
"""

import datetime as dt
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AwareDatetime

from app.audit import AREAS, ActivityFilter, ActivityPage
from app.audit.export import MAX_ROWS, XLSX, activity_workbook

from .deps import ActivityDep, ActivityLogDep, AuthServiceDep, CurrentUser
from .reports import file_response

router = APIRouter(prefix="/audit", tags=["activity log"])


def read_filter(
    since: Annotated[AwareDatetime | None, Query(description="From this moment on, with a time zone.")] = None,
    until: Annotated[AwareDatetime | None, Query(description="Before this moment.")] = None,
    user_id: Annotated[UUID | None, Query(description="What this person did.")] = None,
    area: Annotated[str | None, Query(description=f"One of: {', '.join(AREAS)}.")] = None,
    text: Annotated[str | None, Query(max_length=200, description="Part of a name, a question, the SQL or an address.")] = None,
) -> ActivityFilter:
    if area is not None and area not in AREAS:
        raise HTTPException(status_code=422, detail=f"Unknown area. There are: {', '.join(AREAS)}.")
    return ActivityFilter(since=since, until=until, user_id=user_id, area=area, text=(text or "").strip() or None)


FilterDep = Annotated[ActivityFilter, Depends(read_filter)]


@router.get("", response_model=ActivityPage)
def list_activity(log: ActivityLogDep, only: FilterDep, limit: int = Query(default=50, ge=1, le=200),
                  before_id: int | None = Query(default=None, description="Entries older than this one.")) -> ActivityPage:
    """The newest first. For the next page: before_id = the id of the last one."""
    return log.repository.list(only, limit=limit, before_id=before_id)


@router.get("/export.xlsx", response_class=Response,
            responses={200: {"content": {XLSX: {}}, "description": "The entries as an Excel file."}})
def export_activity(log: ActivityLogDep, only: FilterDep, auth: AuthServiceDep, user: CurrentUser, entry: ActivityDep,
                    time_zone: str = Query(default="UTC", description="For the times in the file, e.g. Europe/Berlin.")) -> Response:
    """The entries of the same filters, the newest 20,000 at most; the file says when it was cut."""
    try:
        zone = ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise HTTPException(status_code=422, detail=f"Unknown time zone {time_zone!r}.") from None
    now = dt.datetime.now(zone)
    person = next((u for u in auth.users.list() if u.id == only.user_id), None) if only.user_id else None
    filters = {
        "From": _moment(only.since, zone) if only.since else "the beginning",
        "Until": _moment(only.until, zone) if only.until else _moment(now, zone),
        "Person": (f"{person.name} ({person.email})" if person else str(only.user_id)) if only.user_id else "everybody",
        "Actions": AREAS[only.area] if only.area else "all",
        "Text": only.text or "",
    }
    page = log.repository.list(only, limit=MAX_ROWS)
    data = activity_workbook(page.items, zone, {
        **filters, "Made": _moment(now, zone), "Made by": f"{user.name} ({user.email})" if user else "",
        "Complete": f"NO: only the newest {MAX_ROWS:,} entries. Choose fewer days for the others." if page.more else "yes",
    })
    entry.add(**{name.lower(): value for name, value in filters.items()})
    return file_response(data, f"activity-log-{now:%Y-%m-%d}.xlsx", XLSX)


def _moment(at: dt.datetime, zone: ZoneInfo) -> str:
    return f"{at.astimezone(zone):%Y-%m-%d %H:%M}"
