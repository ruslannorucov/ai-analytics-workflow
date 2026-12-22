"""Dashboards people build from the results of their analyses. 

Only the daily refresh queries company data; only its insights and the chat use AI.

    service = DashboardService(repository, catalog)
    service.create("Branch sales")
    service.add_card(dashboard_id, run_id, chart=spec)   # or metric="q1_total_sales"
    service.view(dashboard_id)                           # the cards, placed by layout.py
    service.results(dashboard_id)                        # what finished analyses offer ("Add chart")
    service.edit(dashboard_id, cards=[...])              # a save of the Edit mode

models.py    what a card keeps, and what the page gets
service.py   from a recorded result to a card
cards.py     a stored card put together: what was added, refreshed and edited; does it roll?
layout.py    the place of every card
period.py    the dates in the SQL of a card, and how they move with the data
refresh.py   new numbers every day (SQL, no AI), then insights.py: one LLM call for a dashboard
chat.py      the chat of a dashboard: answers, or offers a new analysis (agent.py: the LLM call,
             context.py: what it knows)
"""

from .chat import DashboardChat, DashboardEmptyError
from .models import (
    AvailableResults,
    CardChange,
    CardContent,
    CardEdit,
    CardPeriod,
    DashboardCardView,
    DashboardSummary,
    DashboardView,
    PeriodMode,
)
from .refresh import DashboardRefresher
from .service import MAX_CARDS, CardNotPossibleError, DashboardService

__all__ = [
    "MAX_CARDS",
    "AvailableResults",
    "CardChange",
    "CardContent",
    "CardEdit",
    "CardNotPossibleError",
    "CardPeriod",
    "DashboardCardView",
    "DashboardChat",
    "DashboardEmptyError",
    "DashboardRefresher",
    "DashboardService",
    "DashboardSummary",
    "DashboardView",
    "PeriodMode",
]
