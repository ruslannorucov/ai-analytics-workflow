"""Dashboards people build from the results of their analyses. No AI, no query of company data.

    service = DashboardService(repository, catalog)
    service.create("Branch sales")
    service.add_card(dashboard_id, run_id, chart=spec)   # or metric="q1_total_sales"
    service.view(dashboard_id)                           # the cards, placed by layout.py
    service.results(dashboard_id)                        # what finished analyses offer ("Add chart")
    service.edit(dashboard_id, cards=[...])              # a save of the Edit mode

models.py    what a card keeps, and what the page gets
service.py   from a recorded result to a card
layout.py    the place of every card
chat.py, agent.py   answers from given numbers and offers new analyses; no page uses it yet
"""

from .models import (
    AvailableResults,
    CardChange,
    CardContent,
    CardEdit,
    DashboardCardView,
    DashboardSummary,
    DashboardView,
)
from .service import MAX_CARDS, CardNotPossibleError, DashboardService

__all__ = [
    "MAX_CARDS",
    "AvailableResults",
    "CardChange",
    "CardContent",
    "CardEdit",
    "CardNotPossibleError",
    "DashboardCardView",
    "DashboardService",
    "DashboardSummary",
    "DashboardView",
]
