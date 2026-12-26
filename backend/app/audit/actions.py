"""What is recorded: one action per route, by its method and path.

tests/test_audit_api.py walks through all routes of the API. A new one fails that test until it
is in ROUTES, or in NOT_RECORDED with the reason.

The names are stored in the log, so a name keeps its meaning for ever; a label may change.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Action:
    name: str
    label: str
    area: str
    view: bool = False  # looking at something: at most one row per person and object in a while (log.py)


AREAS = {
    "logins": "Logins",
    "people": "People and roles",
    "analyses": "Questions and analyses",
    "approvals": "Approvals (plan, SQL)",
    "views": "Opened",
    "exports": "Exports",
    "files": "Files",
    "dashboards": "Dashboards",
    "platform": "Platform",
}

_ALL = (
    Action("login", "Login", "logins"),
    Action("logout", "Logout", "logins"),
    Action("owner.created", "First owner created", "logins"),
    Action("password.changed", "Password changed", "logins"),
    Action("password.chosen", "Password chosen with a link", "logins"),
    Action("user.invited", "User invited", "people"),
    Action("user.changed", "User changed", "people"),
    Action("user.link_created", "New link for a user", "people"),
    Action("team.created", "Team created", "people"),
    Action("team.changed", "Team changed", "people"),
    Action("analysis.created", "Analysis started", "analyses"),
    Action("analysis.renamed", "Analysis renamed", "analyses"),
    Action("analysis.brief_changed", "Question changed", "analyses"),
    Action("analysis.asked", "Question in the chat", "analyses"),
    Action("analysis.calculation_accepted", "Offered calculation accepted", "analyses"),
    Action("analysis.combined", "Results combined", "analyses"),
    Action("analysis.charts_changed", "Charts of a report changed", "analyses"),
    Action("analysis.deleted", "Analysis deleted", "analyses"),
    Action("run.stopped", "Calculation stopped", "analyses"),
    Action("run.repeated", "Calculation started again", "analyses"),
    Action("run.deleted", "Calculation deleted", "analyses"),
    Action("approval.answered", "Approval answered", "approvals"),  # when the route refuses it
    Action("plan.approved", "Plan approved", "approvals"),
    Action("plan.change_requested", "Change of the plan requested", "approvals"),
    Action("plan.rejected", "Plan rejected", "approvals"),
    Action("sql.approved", "SQL approved", "approvals"),
    Action("sql.change_requested", "Change of the SQL requested", "approvals"),
    Action("sql.rejected", "SQL rejected", "approvals"),
    Action("analysis.viewed", "Analysis opened", "views", view=True),
    Action("dashboard.viewed", "Dashboard opened", "views", view=True),
    Action("file.viewed", "File details opened", "views", view=True),
    Action("log.viewed", "Activity log opened", "views", view=True),
    Action("report.exported", "Report exported", "exports"),
    Action("log.exported", "Activity log exported", "exports"),
    Action("file.uploaded", "File uploaded", "files"),
    Action("file.deleted", "File deleted", "files"),
    Action("dashboard.created", "Dashboard created", "dashboards"),
    Action("dashboard.changed", "Dashboard changed", "dashboards"),
    Action("dashboard.deleted", "Dashboard deleted", "dashboards"),
    Action("dashboard.card_added", "Result added to a dashboard", "dashboards"),
    Action("dashboard.card_removed", "Result removed from a dashboard", "dashboards"),
    Action("dashboard.filters_saved", "Filters saved for everyone", "dashboards"),
    Action("dashboard.refreshed", "Dashboard refreshed", "dashboards"),
    Action("dashboard.asked", "Question in the chat of a dashboard", "dashboards"),
    Action("dashboard.analysis_accepted", "Offered analysis started", "dashboards"),
    Action("dashboard.planned", "Dashboard planned from a brief", "dashboards"),
    Action("dashboard.built", "Dashboard built from its plan", "dashboards"),
    Action("dashboard.plan_discarded", "Plan of a dashboard discarded", "dashboards"),
    Action("dashboards.refreshed", "All dashboards refreshed", "platform"),
    Action("owner.reset", "Password of an owner removed on the server", "platform"),  # install/analytics.sh
    Action("log.pruned", "Old entries of the activity log removed", "platform"),  # written by migration 030
)
ACTIONS = {action.name: action for action in _ALL}

ROUTES = {
    "POST /auth/login": "login",
    "POST /auth/logout": "logout",
    "POST /auth/setup": "owner.created",
    "POST /auth/password": "password.changed",
    "POST /auth/link/accept": "password.chosen",
    "POST /users": "user.invited",
    "PATCH /users/{user_id}": "user.changed",
    "POST /users/{user_id}/link": "user.link_created",
    "POST /teams": "team.created",
    "PUT /teams/{team_id}": "team.changed",
    "GET /audit": "log.viewed",
    "GET /audit/export.xlsx": "log.exported",
    "POST /analyses": "analysis.created",
    "GET /analyses/{analysis_id}": "analysis.viewed",
    "PATCH /analyses/{analysis_id}": "analysis.renamed",
    "DELETE /analyses/{analysis_id}": "analysis.deleted",
    "PUT /analyses/{analysis_id}/brief": "analysis.brief_changed",
    "GET /analyses/{analysis_id}/messages": "analysis.viewed",
    "POST /analyses/{analysis_id}/messages": "analysis.asked",
    "POST /analyses/{analysis_id}/messages/{message_id}/accept": "analysis.calculation_accepted",
    "POST /analyses/{analysis_id}/messages/{message_id}/retry": "analysis.asked",
    "GET /analyses/{analysis_id}/final-report": "analysis.viewed",
    "POST /analyses/{analysis_id}/final-report": "analysis.combined",
    "GET /analyses/{analysis_id}/final-report.{export_format}": "report.exported",
    "POST /runs": "analysis.created",
    "GET /runs/{run_id}": "analysis.viewed",
    "DELETE /runs/{run_id}": "run.deleted",
    "GET /runs/{run_id}/events": "analysis.viewed",
    "POST /runs/{run_id}/approval": "approval.answered",
    "POST /runs/{run_id}/cancel": "run.stopped",
    "POST /runs/{run_id}/retry": "run.repeated",
    "GET /runs/{run_id}/report/charts": "analysis.viewed",
    "PUT /runs/{run_id}/report/charts": "analysis.charts_changed",
    "DELETE /runs/{run_id}/report/charts": "analysis.charts_changed",
    "POST /runs/{run_id}/report/charts/undo": "analysis.charts_changed",
    "GET /runs/{run_id}/report.{export_format}": "report.exported",
    "POST /uploads": "file.uploaded",
    "GET /uploads/{upload_id}": "file.viewed",
    "DELETE /uploads/{upload_id}": "file.deleted",
    "POST /dashboards": "dashboard.created",
    "GET /dashboards/{dashboard_id}": "dashboard.viewed",
    "PATCH /dashboards/{dashboard_id}": "dashboard.changed",
    "DELETE /dashboards/{dashboard_id}": "dashboard.deleted",
    "POST /dashboards/{dashboard_id}/cards": "dashboard.card_added",
    "DELETE /dashboards/{dashboard_id}/cards/{card_id}": "dashboard.card_removed",
    "GET /dashboards/{dashboard_id}/filters": "dashboard.viewed",
    "PUT /dashboards/{dashboard_id}/filters": "dashboard.filters_saved",
    "POST /dashboards/{dashboard_id}/filtered": "dashboard.viewed",
    "POST /dashboards/{dashboard_id}/refresh": "dashboard.refreshed",
    "POST /dashboards/{dashboard_id}/insights": "dashboard.refreshed",
    "GET /dashboards/{dashboard_id}/messages": "dashboard.viewed",
    "POST /dashboards/{dashboard_id}/messages": "dashboard.asked",
    "POST /dashboards/{dashboard_id}/messages/{message_id}/accept": "dashboard.analysis_accepted",
    "POST /dashboards/{dashboard_id}/messages/{message_id}/retry": "dashboard.asked",
    "POST /dashboards/{dashboard_id}/plan": "dashboard.planned",
    "POST /dashboards/{dashboard_id}/plan/build": "dashboard.built",
    "POST /dashboards/{dashboard_id}/plan/items/{item_id}/retry": "dashboard.built",
    "DELETE /dashboards/{dashboard_id}/plan": "dashboard.plan_discarded",
}

NOT_RECORDED = {
    "GET /health": "no person, no data",
    "GET /workflow": "how the agents are connected; the same for everybody",
    "GET /datasets": "the names of the data sources",
    "GET /datasets/personal-data": "names of columns, for owners; no data",
    "GET /capability-gaps": "what the agents could not do; no data",
    "GET /auth/session": "asked by every page: who is logged in",
    "POST /auth/link": "asks whose link it is; using it is recorded",
    "GET /users": "the list of people, for owners",
    "GET /teams": "the list of teams, for owners",
    "GET /analyses": "the list in the sidebar; opening one is recorded",
    "GET /runs": "a list; opening one is recorded",
    "GET /uploads": "the list in the sidebar; opening one is recorded",
    "GET /dashboards": "the list in the sidebar; opening one is recorded",
    "GET /dashboards/{dashboard_id}/plan": "asked every few seconds while a dashboard is built",
    "GET /dashboards/{dashboard_id}/results": "the names of results that can be added",
    "POST /dashboards/period": "a question of the page before a result is added; changes nothing",
}


def action_of(method: str, route: str) -> Action | None:
    """The action of a request, None for one that is not recorded."""
    name = ROUTES.get(f"{method} {route}")
    return ACTIONS[name] if name else None


def names_in(area: str) -> list[str]:
    return [action.name for action in _ALL if action.area == area]
