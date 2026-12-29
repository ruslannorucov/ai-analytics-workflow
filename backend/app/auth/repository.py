"""The tables of migration 026: users, sessions and links. Tokens arrive here already hashed."""

import datetime as dt
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.teams.scope import FIRST_TEAM

from .models import Role, User

_USER_COLUMNS = """u.id, u.email, u.name, u.role, u.active, u.password_hash IS NOT NULL AS has_password, u.created_at,
    u.last_login_at, u.team_id,
    (SELECT t.name FROM app.teams t WHERE t.id = u.team_id) AS team_name,
    (SELECT t.datasets FROM app.teams t WHERE t.id = u.team_id) AS team_datasets,
    (SELECT l.expires_at FROM app.user_links l WHERE l.user_id = u.id AND l.expires_at > now()) AS link_expires_at"""
_OWNERS_LOCK = 26_001  # changes to who is an owner wait for each other


class UserNotFoundError(Exception):
    """No user with that id."""


class UserExistsError(Exception):
    """Another user has this e-mail address."""


class UserSwitchedOffError(Exception):
    """Somebody who cannot log in gets no link either."""


class UserRepository:
    """transaction: RunRepository.transaction, so the platform keeps one connection pool."""

    def __init__(self, transaction: Callable[[], AbstractContextManager[Connection]]):
        self._transaction = transaction

    # -- users ---------------------------------------------------------------------

    def list(self) -> list[User]:
        with self._transaction() as conn:
            rows = conn.execute(text(f"SELECT {_USER_COLUMNS} FROM app.users u ORDER BY u.active DESC, u.name, u.email")).all()
        return [User.model_validate(row) for row in rows]

    def get(self, user_id: UUID) -> User:
        with self._transaction() as conn:
            return _user(conn, user_id)

    def create(self, email: str, name: str, role: Role, team_id: UUID = FIRST_TEAM) -> User:
        with self._transaction() as conn:
            user_id = conn.execute(
                text("INSERT INTO app.users (email, name, role, team_id) VALUES (:email, :name, :role, :team) "
                     "ON CONFLICT (email) DO NOTHING RETURNING id"),
                {"email": email, "name": name, "role": role, "team": team_id},
            ).scalar_one_or_none()
            if user_id is None:
                raise UserExistsError(f"{email} is already a user.")
            return _user(conn, user_id)

    def update(self, user_id: UUID, *, name: str | None, role: Role | None, active: bool | None,
               team_id: UUID | None = None) -> User | None:
        """Change what is not None. Returns None, and changes nothing, when no active owner would be left.

        Somebody who is switched off is logged out everywhere, and an open link ends.
        """
        with self._transaction() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _OWNERS_LOCK})
            user = _user(conn, user_id)
            stays_owner = (role or user.role) is Role.OWNER and (user.active if active is None else active)
            if _can_own(user) and not stays_owner and _count_owners(conn) == 1:
                return None
            conn.execute(
                text("UPDATE app.users SET name = :name, role = :role, active = :active, team_id = :team WHERE id = :id"),
                {"id": user_id, "name": name or user.name, "role": role or user.role,
                 "active": user.active if active is None else active, "team": team_id or user.team_id},
            )
            if active is False:
                conn.execute(text("DELETE FROM app.sessions WHERE user_id = :id"), {"id": user_id})
                conn.execute(text("DELETE FROM app.user_links WHERE user_id = :id"), {"id": user_id})
            return _user(conn, user_id)

    # -- the first owner -----------------------------------------------------------

    def has_owner(self) -> bool:
        """Can anybody log in and manage the users?"""
        with self._transaction() as conn:
            return _count_owners(conn) > 0

    def create_first_owner(self, email: str, name: str, password_hash: str) -> User | None:
        """None when there is an owner already. An existing user with this address becomes the owner."""
        with self._transaction() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _OWNERS_LOCK})
            if _count_owners(conn):
                return None
            user_id = conn.execute(
                text("INSERT INTO app.users (email, name, role, password_hash) VALUES (:email, :name, 'owner', :hash) "
                     "ON CONFLICT (email) DO UPDATE SET name = excluded.name, role = 'owner', active = true, "
                     "password_hash = excluded.password_hash RETURNING id"),
                {"email": email, "name": name, "hash": password_hash},
            ).scalar_one()
            conn.execute(text("DELETE FROM app.sessions WHERE user_id = :id"), {"id": user_id})
            return _user(conn, user_id)

    # -- passwords -----------------------------------------------------------------

    def credentials(self, email: str) -> tuple[UUID, str] | None:
        """The id and password hash of somebody who may log in."""
        with self._transaction() as conn:
            row = conn.execute(
                text("SELECT id, password_hash FROM app.users "
                     "WHERE email = :email AND active AND password_hash IS NOT NULL"),
                {"email": email},
            ).one_or_none()
        return (row.id, row.password_hash) if row else None

    def set_password(self, user_id: UUID, password_hash: str) -> None:
        """Whoever was logged in with the old password is logged out."""
        with self._transaction() as conn:
            _set_password(conn, user_id, password_hash)

    # -- links to choose a password ------------------------------------------------

    def put_link(self, user_id: UUID, token_hash: str, valid_for: dt.timedelta) -> User:
        """A new link for this person; the earlier one stops working."""
        with self._transaction() as conn:
            if not _user(conn, user_id).active:
                raise UserSwitchedOffError("This person is switched off. Switch them on first.")
            conn.execute(
                text("INSERT INTO app.user_links (user_id, token_hash, expires_at) VALUES (:id, :hash, now() + :valid) "
                     "ON CONFLICT (user_id) DO UPDATE SET token_hash = excluded.token_hash, "
                     "created_at = now(), expires_at = excluded.expires_at"),
                {"id": user_id, "hash": token_hash, "valid": valid_for},
            )
            return _user(conn, user_id)

    def user_of_link(self, token_hash: str) -> User | None:
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_USER_COLUMNS} FROM app.users u JOIN app.user_links k ON k.user_id = u.id "
                     "WHERE k.token_hash = :hash AND k.expires_at > now() AND u.active"),
                {"hash": token_hash},
            ).one_or_none()
        return User.model_validate(row) if row else None

    def use_link(self, token_hash: str, password_hash: str) -> UUID | None:
        """Set the password and end the link, together: of two uses at the same moment, one gets None."""
        with self._transaction() as conn:
            user_id = conn.execute(
                text("DELETE FROM app.user_links k USING app.users u WHERE k.token_hash = :hash "
                     "AND k.expires_at > now() AND u.id = k.user_id AND u.active RETURNING k.user_id"),
                {"hash": token_hash},
            ).scalar_one_or_none()
            if user_id is not None:
                _set_password(conn, user_id, password_hash)
        return user_id

    # -- sessions ------------------------------------------------------------------

    def add_session(self, user_id: UUID, token_hash: str, valid_for: dt.timedelta) -> User:
        with self._transaction() as conn:
            conn.execute(text("DELETE FROM app.sessions WHERE expires_at <= now()"))
            conn.execute(
                text("INSERT INTO app.sessions (token_hash, user_id, expires_at) VALUES (:hash, :id, now() + :valid)"),
                {"hash": token_hash, "id": user_id, "valid": valid_for},
            )
            conn.execute(text("UPDATE app.users SET last_login_at = now() WHERE id = :id"), {"id": user_id})
            return _user(conn, user_id)

    def user_of_session(self, token_hash: str, idle: dt.timedelta) -> User | None:
        """The user, unless the session is over or was not used for `idle`. Notes that it is used now."""
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_USER_COLUMNS} FROM app.users u JOIN app.sessions s ON s.user_id = u.id "
                     "WHERE s.token_hash = :hash AND s.expires_at > now() AND s.last_used_at > now() - :idle AND u.active"),
                {"hash": token_hash, "idle": idle},
            ).one_or_none()
            if row:  # not at every request: a page sends several at once
                conn.execute(text("UPDATE app.sessions SET last_used_at = now() "
                                  "WHERE token_hash = :hash AND last_used_at < now() - interval '5 minutes'"),
                             {"hash": token_hash})
        return User.model_validate(row) if row else None

    def end_session(self, token_hash: str) -> None:
        with self._transaction() as conn:
            conn.execute(text("DELETE FROM app.sessions WHERE token_hash = :hash"), {"hash": token_hash})


def _user(conn: Connection, user_id: UUID) -> User:
    row = conn.execute(text(f"SELECT {_USER_COLUMNS} FROM app.users u WHERE u.id = :id"), {"id": user_id}).one_or_none()
    if row is None:
        raise UserNotFoundError(f"User {user_id} not found.")
    return User.model_validate(row)


def _can_own(user: User) -> bool:
    return user.role is Role.OWNER and user.active and user.has_password


def _count_owners(conn: Connection) -> int:
    """Owners who can log in: somebody who never opened the invitation does not count."""
    count: Any = conn.execute(
        text("SELECT count(*) FROM app.users WHERE role = 'owner' AND active AND password_hash IS NOT NULL")
    ).scalar_one()
    return int(count)


def _set_password(conn: Connection, user_id: UUID, password_hash: str) -> None:
    conn.execute(text("UPDATE app.users SET password_hash = :hash WHERE id = :id"), {"id": user_id, "hash": password_hash})
    conn.execute(text("DELETE FROM app.sessions WHERE user_id = :id"), {"id": user_id})
