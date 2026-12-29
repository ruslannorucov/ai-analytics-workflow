"""FastAPI dependencies: how an endpoint gets the shared objects it needs.

The objects are created once at startup (see app/main.py, lifespan) and kept on
app.state. Endpoints ask for them with Depends(...) instead of creating their own,
and tests can swap them with app.dependency_overrides.
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError

from app.audit import ActivityLog, Entry, Outcome
from app.auth import AuthService, Role, User
from app.chat import AnalystChat
from app.config import Settings
from app.dashboards import DashboardBuilder, DashboardChat, DashboardFilters, DashboardRefresher, DashboardService
from app.datasets import DatasetCatalog
from app.history import RunNotFoundError, RunRepository
from app.personal_data import PersonalDataCheck
from app.teams import FIRST_TEAM, Scope, TeamRepository, enter
from app.workflow.executor import RunExecutor


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_datasets(request: Request) -> DatasetCatalog:
    return request.app.state.datasets


def get_run_repository(request: Request) -> RunRepository:
    return request.app.state.run_repository


def get_run_executor(request: Request) -> RunExecutor:
    return request.app.state.run_executor


def get_dashboards(request: Request) -> DashboardService:
    return request.app.state.dashboards


def get_dashboard_filters(request: Request) -> DashboardFilters:
    return request.app.state.dashboard_filters


def get_dashboard_builder(request: Request) -> DashboardBuilder:
    return request.app.state.dashboard_builder


def get_teams(request: Request) -> TeamRepository:
    return request.app.state.teams


def get_personal_data_check(request: Request) -> PersonalDataCheck:
    return request.app.state.personal_data


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DatasetsDep = Annotated[DatasetCatalog, Depends(get_datasets)]
RunRepositoryDep = Annotated[RunRepository, Depends(get_run_repository)]
RunExecutorDep = Annotated[RunExecutor, Depends(get_run_executor)]
DashboardsDep = Annotated[DashboardService, Depends(get_dashboards)]
DashboardFiltersDep = Annotated[DashboardFilters, Depends(get_dashboard_filters)]
DashboardBuilderDep = Annotated[DashboardBuilder, Depends(get_dashboard_builder)]
TeamsDep = Annotated[TeamRepository, Depends(get_teams)]
PersonalDataDep = Annotated[PersonalDataCheck, Depends(get_personal_data_check)]


def get_analyst_chat(
    settings: SettingsDep, runs: RunRepositoryDep, datasets: DatasetsDep, executor: RunExecutorDep
) -> AnalystChat:
    """The analysis chat; a calculation it starts goes to the same background executor as every run."""
    return AnalystChat(settings, runs, datasets, start_run=executor.start, progress=executor.runner)


AnalystChatDep = Annotated[AnalystChat, Depends(get_analyst_chat)]


def get_dashboard_chat(
    settings: SettingsDep, runs: RunRepositoryDep, filters: DashboardFiltersDep, dashboards: DashboardsDep, datasets: DatasetsDep,
    executor: RunExecutorDep,
) -> DashboardChat:
    """The chat of the dashboards; an analysis it starts goes to the same background executor as every run."""
    return DashboardChat(settings, runs, dashboards, datasets, start_run=executor.start, filters=filters)


DashboardChatDep = Annotated[DashboardChat, Depends(get_dashboard_chat)]


def get_dashboard_refresher(settings: SettingsDep, runs: RunRepositoryDep, datasets: DatasetsDep) -> DashboardRefresher:
    return DashboardRefresher(settings, runs, datasets)


DashboardRefresherDep = Annotated[DashboardRefresher, Depends(get_dashboard_refresher)]


# -- who is asking, and may they? (M2, app/auth) ---------------------------------------
#
# Every permission is decided here. main.py puts require_viewer in front of every router
# except /health and /auth; a route that changes something or spends LLM tokens adds
# require_member. tests/test_auth_api.py walks through all routes and fails for one that
# is open by mistake.

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def session_cookie(request: Request) -> str:
    """The name of the cookie. Browsers accept a name with __Host- only over https, from this very
    address and for all of it, so no neighbouring site can plant one."""
    return "__Host-session" if request.url.scheme == "https" else "session"


def get_client_address(request: Request) -> str:
    header = request.app.state.settings.client_ip_header
    return (header and request.headers.get(header)) or (request.client.host if request.client else "unknown")


ClientAddress = Annotated[str, Depends(get_client_address)]


def get_auth(request: Request) -> AuthService:
    return request.app.state.auth


AuthServiceDep = Annotated[AuthService, Depends(get_auth)]


def get_current_user(request: Request, auth: AuthServiceDep) -> User | None:
    """The user of the session cookie; asked once per request, however many dependencies need it."""
    return auth.user_of(request.cookies.get(session_cookie(request)))


CurrentUser = Annotated[User | None, Depends(get_current_user)]


def granted_role(settings: Settings, user: User | None) -> Role | None:
    """What this request may do. None: nothing before a login."""
    if settings.access_mode == "open":
        return Role.OWNER
    if user is not None:
        return user.role
    return Role.VIEWER if settings.access_mode == "public_view" else None


def check_role(settings: Settings, user: User | None, needed: Role) -> None:
    role = granted_role(settings, user)
    if role is not None and role.includes(needed):
        return
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Log in to do this.")
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Only an owner can do this." if needed is Role.OWNER
        else "Your role is Viewer: you can look and export. Ask an owner for the role Member.",
    )


def get_scope(user: CurrentUser, teams: TeamsDep) -> Scope:
    """The team of the request. Without a login (ACCESS_MODE public_view and open) it is the first one."""
    return user.scope if user is not None else teams.get(FIRST_TEAM).scope


async def enter_team(scope: Annotated[Scope, Depends(get_scope)]) -> None:
    """From here on the request works for its team: the database shows only the rows of that team, and the
    catalog only its data sources (app/teams/scope.py). main.py puts it in front of every router with data.

    async on purpose: a sync dependency runs in a thread with a context of its own, and what it sets is lost.
    """
    enter(scope)


def require_viewer(settings: SettingsDep, user: CurrentUser) -> None:
    check_role(settings, user, Role.VIEWER)


def require_member(settings: SettingsDep, user: CurrentUser) -> None:
    check_role(settings, user, Role.MEMBER)


def require_member_to_force(settings: SettingsDep, user: CurrentUser, force: bool = False) -> None:
    """For routes that a viewer's page calls too, where only ?force=true is work."""
    if force:
        check_role(settings, user, Role.MEMBER)


def require_owner(settings: SettingsDep, user: CurrentUser) -> None:
    check_role(settings, user, Role.OWNER)


NEEDS_MEMBER = {
    401: {"description": "Not logged in."},
    403: {"description": "The role Viewer cannot do this."},
}


# -- the activity log (app/audit) ------------------------------------------------------


def get_activity_log(request: Request) -> ActivityLog:
    return request.app.state.activity


ActivityLogDep = Annotated[ActivityLog, Depends(get_activity_log)]


def record_activity(request: Request, log: ActivityLogDep, user: CurrentUser, address: ClientAddress) -> Iterator[Entry]:
    """Writes down what the request did (app/audit/actions.py: which requests, and as what).

    main.py puts it in front of every router, before the check of the role, so that it also hears
    of a refusal. A route that knows more asks for the same entry (ActivityDep) and adds to it.
    Not recorded: what did not happen because it was not found, not possible now or not valid.
    """
    entry = log.entry(request.method, request.scope["route"].path_format, request.path_params, user, address)
    try:
        yield entry
    except HTTPException as exc:
        if exc.status_code == status.HTTP_403_FORBIDDEN:
            entry.refuse(str(exc.detail))
        if entry.outcome is Outcome.REFUSED:
            log.write(entry)
        raise
    except (RunNotFoundError, RequestValidationError):
        raise
    except Exception:
        entry.outcome = Outcome.FAILED
        log.write(entry)
        raise
    log.write(entry)


#: scope: written before the answer is sent, so whoever got an answer is in the log.
RECORDED = Depends(record_activity, scope="function")
ActivityDep = Annotated[Entry, RECORDED]


def forbid_cross_site(request: Request) -> None:
    """Another website must not make the browser of a logged-in person change something here.

    Browsers say where a request comes from in Sec-Fetch-Site; scripts and tests send no such header.
    """
    if request.method not in SAFE_METHODS and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This request came from another website.")
