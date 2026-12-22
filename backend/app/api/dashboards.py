"""Dashboards: yesterday's numbers of a dataset, compared with a usual day.

GET needs no access code: a day is computed once from fixed queries and then read
from its snapshot, and no AI is called. Computing a day again (refresh) does need it.

Every day has a chat (/messages?day=...). It answers from the numbers of that day; when
a question needs other numbers it offers a new analysis, which starts only when the user
accepts. Asking and accepting need the access code, reading does not.
"""

import datetime as dt
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, status

from app.chat import EditNotPossibleError, OfferNotOpenError, RetryNotPossibleError
from app.dashboards import DashboardView, DayNotAvailableError, UnknownDashboardError
from app.history import RunNotFoundError

from .analyses import check_message
from .deps import DashboardChatDep, DashboardsDep, SettingsDep, require_access_code
from .schemas import DashboardList, DashboardMessageCreate, DashboardMessageRetry, MessageList

router = APIRouter(prefix="/dashboards", tags=["dashboards"])

NOT_FOUND = {404: {"description": "No such dashboard, or no data for that day."}}
NEEDS_CODE = {401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."}}


@router.get("", response_model=DashboardList)
def list_dashboards(dashboards: DashboardsDep) -> DashboardList:
    """The dashboards by name, each with the newest day that was computed."""
    return DashboardList(items=dashboards.summaries())


@router.get("/{dashboard_id}", response_model=DashboardView, responses=NOT_FOUND)
def get_dashboard(dashboard_id: str, dashboards: DashboardsDep, day: dt.date | None = None) -> DashboardView:
    """One day of a dashboard. Without `day`: the latest day with data, normally yesterday."""
    return _view(dashboards, dashboard_id, day)


@router.post(
    "/{dashboard_id}/refresh",
    response_model=DashboardView,
    dependencies=[Depends(require_access_code)],
    responses={**NOT_FOUND, **NEEDS_CODE},
)
def refresh_dashboard(dashboard_id: str, dashboards: DashboardsDep, day: dt.date | None = None) -> DashboardView:
    """Compute a day again, e.g. after its data was corrected. Replaces the snapshot of that day."""
    return _view(dashboards, dashboard_id, day, refresh=True)


@router.get("/{dashboard_id}/messages", response_model=MessageList, responses=NOT_FOUND)
def list_messages(dashboard_id: str, day: dt.date, chat: DashboardChatDep) -> MessageList:
    """The chat of a day, oldest first. Empty when nobody asked anything yet."""
    with _http_errors():
        return MessageList(items=chat.messages(dashboard_id, day))


@router.post(
    "/{dashboard_id}/messages",
    response_model=MessageList,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_access_code)],
    responses={**NOT_FOUND, **NEEDS_CODE, 409: {"description": "edit_of is not your newest question."}},
)
def post_message(dashboard_id: str, day: dt.date, body: DashboardMessageCreate, settings: SettingsDep,
                 chat: DashboardChatDep) -> MessageList:
    """Ask about a day of the dashboard. Returns your message and the answer (both recorded).

    The answer's kind says what happened: answer, clarification, offer (this needs a new
    analysis: POST .../messages/{id}/accept starts it), new_analysis (you said yes to an
    offer: details.analysis_id is the analysis) or error. One LLM call, a few seconds.
    """
    text = check_message(body.text, settings)
    with _http_errors():
        return MessageList(items=chat.ask(dashboard_id, day, text, body.scope, body.edit_of))


@router.post(
    "/{dashboard_id}/messages/{message_id}/accept",
    response_model=MessageList,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_access_code)],
    responses={**NOT_FOUND, **NEEDS_CODE, 409: {"description": "The offer is not open any more."}},
)
def accept_offer(dashboard_id: str, message_id: int, day: dt.date, chat: DashboardChatDep) -> MessageList:
    """Start the analysis an offer proposed (the "Start new analysis" button). No LLM call.

    Returns your yes and the answer; the new analysis is at /analyses/{details.analysis_id}
    and asks for the approval of its plan as usual.
    """
    with _http_errors():
        return MessageList(items=chat.accept_offer(dashboard_id, day, message_id))


@router.post(
    "/{dashboard_id}/messages/{message_id}/retry",
    response_model=MessageList,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_access_code)],
    responses={**NOT_FOUND, **NEEDS_CODE, 409: {"description": "The message is not the newest error."}},
)
def retry_message(dashboard_id: str, message_id: int, day: dt.date, body: DashboardMessageRetry,
                  chat: DashboardChatDep) -> MessageList:
    """Answer the question behind an error message again. Only the new answer is returned."""
    with _http_errors():
        return MessageList(items=[chat.retry(dashboard_id, day, message_id, body.scope)])


def _view(dashboards, dashboard_id: str, day: dt.date | None, refresh: bool = False) -> DashboardView:
    with _http_errors():
        return dashboards.view(dashboard_id, day, refresh=refresh)


@contextmanager
def _http_errors() -> Iterator[None]:
    try:
        yield
    except (UnknownDashboardError, DayNotAvailableError, RunNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except (EditNotPossibleError, OfferNotOpenError, RetryNotPossibleError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
