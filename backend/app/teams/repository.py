"""The table app.teams (migration 032)."""

import datetime as dt
from collections.abc import Callable
from contextlib import AbstractContextManager
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .scope import FIRST_TEAM, Scope

_COLUMNS = ("t.id, t.name, t.datasets, t.created_at, "
            "(SELECT count(*) FROM app.users u WHERE u.team_id = t.id AND u.active) AS people")


class TeamNotFoundError(Exception):
    """No team with that id."""


class TeamExistsError(Exception):
    """Another team has this name."""


class Team(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    datasets: list[str] | None  # None: every data source, later ones too
    people: int  # who can log in
    created_at: dt.datetime

    @property
    def scope(self) -> Scope:
        return Scope(self.id, None if self.datasets is None else frozenset(self.datasets))


class TeamRepository:
    """transaction: RunRepository.transaction, so the platform keeps one connection pool."""

    def __init__(self, transaction: Callable[[], AbstractContextManager[Connection]]):
        self._transaction = transaction

    def all(self) -> list[Team]:
        """The first team first, then by name."""
        with self._transaction() as conn:
            rows = conn.execute(text(f"SELECT {_COLUMNS} FROM app.teams t ORDER BY t.id <> :first, lower(t.name)"),
                                {"first": FIRST_TEAM}).all()
        return [Team.model_validate(row) for row in rows]

    def get(self, team_id: UUID) -> Team:
        with self._transaction() as conn:
            return _team(conn, team_id)

    def create(self, name: str, datasets: list[str] | None) -> Team:
        with self._transaction() as conn:
            team_id = conn.execute(
                text("INSERT INTO app.teams (name, datasets) VALUES (:name, :datasets) "
                     "ON CONFLICT (lower(name)) DO NOTHING RETURNING id"),
                {"name": name, "datasets": datasets},
            ).scalar_one_or_none()
            if team_id is None:
                raise TeamExistsError(f"There is a team called {name} already.")
            return _team(conn, team_id)

    def update(self, team_id: UUID, name: str, datasets: list[str] | None) -> Team:
        with self._transaction() as conn:
            taken = conn.execute(text("SELECT 1 FROM app.teams WHERE lower(name) = lower(:name) AND id <> :id"),
                                 {"name": name, "id": team_id}).one_or_none()
            if taken:
                raise TeamExistsError(f"There is a team called {name} already.")
            conn.execute(text("UPDATE app.teams SET name = :name, datasets = :datasets WHERE id = :id"),
                         {"id": team_id, "name": name, "datasets": datasets})
            return _team(conn, team_id)


def _team(conn: Connection, team_id: UUID) -> Team:
    row = conn.execute(text(f"SELECT {_COLUMNS} FROM app.teams t WHERE t.id = :id"), {"id": team_id}).one_or_none()
    if row is None:
        raise TeamNotFoundError(f"Team {team_id} not found.")
    return Team.model_validate(row)
