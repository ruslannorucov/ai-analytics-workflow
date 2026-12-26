"""For which team is the platform working right now?

The API says it once per request (enter_team in app/api/deps.py). Everything below asks here:

- the repository tells the database, whose row-level security shows only the rows of that team
  (migration 032)
- the dataset catalog offers only the data sources of that team

    with working_for(user.scope): ...
    with every_team(): ...          # the platform's own work: recovery, the daily token limit

A ContextVar follows a request into its worker threads by itself, but not into the platform's own
thread pools: hand them in_this_scope(work).

Outside of any scope it is the first team with every data source, which is what an installation
without teams, a script and most tests are.
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from typing import TypeVar
from uuid import UUID

T = TypeVar("T")

FIRST_TEAM = UUID("00000000-0000-0000-0000-000000000001")  # created by migration 032


@dataclass(frozen=True)
class Scope:
    team_id: UUID | None = FIRST_TEAM  # None: every team
    datasets: frozenset[str] | None = None  # None: every data source

    @property
    def database_setting(self) -> str:
        """app.team_id for the transaction. Empty for the first team, which the database assumes itself."""
        if self.team_id is None:
            return "*"
        return "" if self.team_id == FIRST_TEAM else str(self.team_id)

    def may_use(self, dataset_id: str) -> bool:
        return self.datasets is None or dataset_id in self.datasets


_EVERYTHING = Scope(team_id=None)
_scope: ContextVar[Scope] = ContextVar("team_scope", default=Scope())


def current_scope() -> Scope:
    return _scope.get()


def enter(scope: Scope) -> None:
    """For the rest of this context, e.g. one request."""
    _scope.set(scope)


@contextmanager
def working_for(scope: Scope) -> Iterator[None]:
    token = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(token)


def every_team() -> AbstractContextManager[None]:
    return working_for(_EVERYTHING)


def in_this_scope(work: Callable[..., T]) -> Callable[..., T]:
    """`work`, for the same team when another thread does it."""
    scope = current_scope()

    @wraps(work)
    def scoped(*args, **kwargs) -> T:
        with working_for(scope):
            return work(*args, **kwargs)

    return scoped
