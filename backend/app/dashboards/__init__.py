"""Daily dashboards: yesterday compared with a usual day, computed by code from approved SQL.

    service = DashboardService(catalog, repository)
    service.summaries()                   # the dashboards of the datasets
    service.view("restaurant_overview")   # the latest day; day=... for an earlier one

The SQL and the layout of a dashboard are in its dataset template ([dashboard]);
compute.py turns the rows into numbers, service.py decides when to compute and
keeps one snapshot per day (app.dashboard_snapshots).

    DashboardChat(settings, repository, service, start_run).ask(id, day, "Why is Khatai up?")

chat.py answers questions from these numbers; agent.py is its LLM call. Any other
number needs a new analysis, which starts only after the user agrees.
"""

from .chat import DashboardChat
from .models import DashboardNumbers, DashboardSummary, DashboardView
from .service import DashboardService, DayNotAvailableError, UnknownDashboardError

__all__ = [
    "DashboardChat",
    "DashboardNumbers",
    "DashboardService",
    "DashboardSummary",
    "DashboardView",
    "DayNotAvailableError",
    "UnknownDashboardError",
]
