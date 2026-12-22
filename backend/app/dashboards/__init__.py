"""Daily dashboards: yesterday compared with a usual day, computed by code from approved SQL.

    service = DashboardService(catalog, repository)
    service.summaries()                   # the dashboards of the datasets
    service.view("restaurant_overview")   # the latest day; day=... for an earlier one

The SQL and the layout of a dashboard are in its dataset template ([dashboard]);
compute.py turns the rows into numbers, service.py decides when to compute and
keeps one snapshot per day (app.dashboard_snapshots).
"""

from .models import DashboardNumbers, DashboardSummary, DashboardView
from .service import DashboardService, DayNotAvailableError, UnknownDashboardError

__all__ = [
    "DashboardNumbers",
    "DashboardService",
    "DashboardSummary",
    "DashboardView",
    "DayNotAvailableError",
    "UnknownDashboardError",
]
