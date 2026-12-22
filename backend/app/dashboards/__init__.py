"""Dashboards people build from the results of their analyses. 

Only the daily refresh and the filters query company data; only its insights, the chat and the plan
from a brief use AI.

    service = DashboardService(repository, catalog)
    service.create("Branch sales")
    service.add_card(dashboard_id, run_id, chart=spec)   # or metric="q1_total_sales"
    service.view(dashboard_id)                           # the cards, placed by layout.py
    service.results(dashboard_id)                        # what finished analyses offer ("Add chart")
    service.edit(dashboard_id, cards=[...])              # a save of the Edit mode
    DashboardFilters(service, catalog).view(dashboard_id, ActiveFilters(...))   # filtered, not stored

models.py    what a card keeps, and what the page gets
service.py   from a recorded result to a card
cards.py     a stored card put together: what was added, refreshed and edited; does it roll?
layout.py    the place of every card
period.py    the dates in the SQL of a card, and how they move with the data
filters      filter_sql.py puts a filter into the SQL of a card; fields.py says what can be
             filtered; filtering.py: the page through filters that are not stored
calculate.py the SQL of a card run again, about other days or a part of the data
refresh.py   new numbers every day (SQL, no AI), then insights.py: one LLM call for a dashboard
builder.py   a whole dashboard from a brief: planner.py proposes (LLM), plan.py is what is stored,
             the new analyses run one after another and their results land here
chat.py      the chat of a dashboard: answers, or offers a new analysis (agent.py: the LLM call,
             context.py: what it knows)
"""

from .builder import DashboardBuilder, PlanNotPossibleError
from .chat import DashboardChat, DashboardEmptyError
from .filtering import DashboardFilters
from .models import (
    ActiveFilters,
    AvailableResults,
    CardChange,
    CardContent,
    CardEdit,
    CardPeriod,
    DashboardCardView,
    DashboardSummary,
    DashboardView,
    FilterOptions,
    Filters,
    PeriodMode,
)
from .plan import DashboardPlan, PlanItem
from .refresh import DashboardRefresher
from .service import MAX_CARDS, CardNotPossibleError, DashboardService

__all__ = [
    "MAX_CARDS",
    "ActiveFilters",
    "AvailableResults",
    "CardChange",
    "CardContent",
    "CardEdit",
    "CardNotPossibleError",
    "CardPeriod",
    "DashboardBuilder",
    "DashboardCardView",
    "DashboardChat",
    "DashboardEmptyError",
    "DashboardFilters",
    "DashboardPlan",
    "DashboardRefresher",
    "DashboardService",
    "DashboardSummary",
    "DashboardView",
    "FilterOptions",
    "Filters",
    "PeriodMode",
    "PlanItem",
    "PlanNotPossibleError",
]
