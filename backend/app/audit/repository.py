"""The table of migration 030. There is no way here to change or delete a row, on purpose."""

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .actions import names_in
from .models import ActivityFilter, ActivityPage, ActivityRecord, Outcome

#: What an object is called now, also when it was just deleted (hidden), and its data sources. A
#: calculation is part of its analysis: that is the object people know.
_NAMES = {
    "analysis": "SELECT 'analysis' AS type, a.id::text AS id, a.title AS name, "
                "       jsonb_build_object('data', jsonb_build_array(a.dataset)) AS details "
                "FROM app.analyses a WHERE a.id = CAST(:id AS uuid)",
    "run": "SELECT 'analysis' AS type, a.id::text AS id, a.title AS name, "
           "       jsonb_build_object('data', jsonb_build_array(r.dataset), 'result', r.seq) AS details "
           "FROM app.runs r JOIN app.analyses a ON a.id = r.analysis_id WHERE r.id = CAST(:id AS uuid)",
    "dashboard": "SELECT 'dashboard' AS type, d.id::text AS id, d.title AS name, "
                 "       jsonb_build_object('data', COALESCE((SELECT jsonb_agg(DISTINCT c.dataset) "
                 "           FROM app.dashboard_cards c WHERE c.dashboard_id = d.id), '[]')) AS details "
                 "FROM app.dashboards d WHERE d.id = CAST(:id AS uuid)",
    "file": "SELECT 'file' AS type, u.id AS id, u.name AS name, "
            "       jsonb_build_object('file', u.filename) AS details FROM app.uploads u WHERE u.id = :id",
    "user": "SELECT 'user' AS type, u.id::text AS id, u.name AS name, "
            "       jsonb_build_object('email', u.email) AS details FROM app.users u WHERE u.id = CAST(:id AS uuid)",
    "team": "SELECT 'team' AS type, t.id::text AS id, t.name AS name, '{}'::jsonb AS details "
            "FROM app.teams t WHERE t.id = CAST(:id AS uuid)",
}


class AuditRepository:
    """transaction: RunRepository.transaction, so the platform keeps one connection pool."""

    def __init__(self, transaction: Callable[[], AbstractContextManager[Connection]]):
        self._transaction = transaction

    def target(self, kind: str, target_id: str) -> tuple[str, str, str, dict[str, Any]] | None:
        """Type, id, name and data sources of what a request is about; None when it does not exist."""
        with self._transaction() as conn:
            row = conn.execute(text(_NAMES[kind]), {"id": target_id}).one_or_none()
        return tuple(row) if row else None

    def add(self, *, action: str, outcome: Outcome, user_name: str, user_id: UUID | None = None,
            user_email: str | None = None, user_role: str | None = None, target_type: str | None = None,
            target_id: str | None = None, target_name: str | None = None, details: dict[str, Any] | None = None,
            address: str | None = None) -> None:
        with self._transaction() as conn:
            conn.execute(
                text("INSERT INTO app.audit_log (user_id, user_name, user_email, user_role, action, outcome, "
                     "target_type, target_id, target_name, details, address) VALUES (:user_id, :user_name, :user_email, "
                     ":user_role, :action, :outcome, :target_type, :target_id, :target_name, CAST(:details AS jsonb), "
                     ":address)"),
                {"user_id": user_id, "user_name": user_name, "user_email": user_email, "user_role": user_role,
                 "action": action, "outcome": outcome, "target_type": target_type, "target_id": target_id,
                 "target_name": target_name, "address": address,
                 "details": json.dumps(to_jsonable_python(details or {}), ensure_ascii=False)},
            )

    def list(self, only: ActivityFilter, *, limit: int, before_id: int | None = None) -> ActivityPage:
        """The newest first."""
        conditions, values = ["true"], {"limit": limit + 1}
        for condition, name, value in (
            ("id < :before_id", "before_id", before_id),
            ("at >= :since", "since", only.since),
            ("at < :until", "until", only.until),
            ("user_id = :user_id", "user_id", only.user_id),
            ("action = ANY(:actions)", "actions", names_in(only.area) if only.area else None),
            ("concat_ws(' ', user_name, user_email, target_name, address, details::text) ILIKE :text", "text",
             _contains(only.text) if only.text else None),
        ):
            if value is not None:
                conditions.append(condition)
                values[name] = value
        with self._transaction() as conn:
            rows = conn.execute(text(f"SELECT * FROM app.audit_log WHERE {' AND '.join(conditions)} "
                                     "ORDER BY id DESC LIMIT :limit"), values).all()
        return ActivityPage(items=[ActivityRecord.model_validate(row) for row in rows[:limit]], more=len(rows) > limit)

    def prune(self, keep_months: int) -> int:
        """Remove what is older. The database refuses less than 12 months and records what it removed."""
        with self._transaction() as conn:
            return conn.execute(text("SELECT app.prune_audit_log(:months)"), {"months": keep_months}).scalar_one()


def _contains(part: str) -> str:
    """A pattern for ILIKE that takes % and _ as they are."""
    return "%" + "".join(f"\\{char}" if char in "\\%_" else char for char in part) + "%"
