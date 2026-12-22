"""Dashboards: yesterday's numbers of a dataset, compared with a usual day.

GET needs no access code: a day is computed once from fixed queries and then read
from its snapshot, and no AI is called. Computing a day again (refresh) does need it.
"""

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException

from app.dashboards import DashboardView, DayNotAvailableError, UnknownDashboardError

from .deps import DashboardsDep, require_access_code
from .schemas import DashboardList

router = APIRouter(prefix="/dashboards", tags=["dashboards"])

NOT_FOUND = {404: {"description": "No such dashboard, or no data for that day."}}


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
    responses={**NOT_FOUND, 401: {"description": "This demo needs an access code (DEMO_ACCESS_CODE is set)."}},
)
def refresh_dashboard(dashboard_id: str, dashboards: DashboardsDep, day: dt.date | None = None) -> DashboardView:
    """Compute a day again, e.g. after its data was corrected. Replaces the snapshot of that day."""
    return _view(dashboards, dashboard_id, day, refresh=True)


def _view(dashboards, dashboard_id: str, day: dt.date | None, refresh: bool = False) -> DashboardView:
    try:
        return dashboards.view(dashboard_id, day, refresh=refresh)
    except (UnknownDashboardError, DayNotAvailableError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
