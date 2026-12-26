"""Writes the activity log: one Entry per request, filled by the route, stored when it is over."""

import logging
import threading
import time
from collections.abc import Mapping
from typing import Any

from app.auth import User
from app.history import RunHistoryError

from .actions import ACTIONS, Action, action_of
from .models import Outcome
from .repository import AuditRepository

logger = logging.getLogger(__name__)

PLATFORM = "The platform"  # the name of whoever did it, for the nightly jobs
NOBODY = "Not logged in"
VIEW_WINDOW_SECONDS = 30 * 60  # an open page asks again and again: that is one look

#: Which part of the address says what a request is about, the most exact one first.
_TARGETS = {"run_id": "run", "analysis_id": "analysis", "dashboard_id": "dashboard", "upload_id": "file",
            "user_id": "user", "team_id": "team"}


class Entry:
    """What one request does. The route adds what only it knows; most of it is known already."""

    def __init__(self, action: Action | None, user: User | None, address: str | None, params: Mapping[str, Any]):
        self.action = action
        self.user = user
        self.address = address
        self.outcome = Outcome.DONE
        self.details: dict[str, Any] = {}
        self.target: tuple[str, str] | None = next(
            ((kind, str(params[name])) for name, kind in _TARGETS.items() if name in params), None)

    def about(self, kind: str, target_id: Any) -> None:
        """The object of the action, for a route that creates it."""
        self.target = (kind, str(target_id))

    def name(self, action: str) -> None:
        """A more exact action than the one of the route."""
        self.action = ACTIONS[action]

    def add(self, **details: Any) -> None:
        """What the action was about. Nothing secret: owners read it. Empty values are left out."""
        self.details |= {key: value for key, value in details.items() if value not in (None, "", [], {})}

    def refuse(self, reason: str) -> None:
        self.outcome = Outcome.REFUSED
        self.add(reason=reason)

    def skip(self) -> None:
        """Nothing worth a row happened."""
        self.action = None


class ActivityLog:
    """view_window: how long a repeated look at the same thing is the same look."""

    def __init__(self, repository: AuditRepository, *, view_window: float = VIEW_WINDOW_SECONDS):
        self.repository = repository
        self._window = view_window
        self._seen: dict[tuple, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def entry(method: str, route: str, params: Mapping[str, Any], user: User | None, address: str | None) -> Entry:
        return Entry(action_of(method, route), user, address, params)

    def write(self, entry: Entry) -> None:
        """Store it. The action has happened already, so a failure here is reported, not raised."""
        if entry.action is None or (entry.action.view and entry.user is None):
            return
        try:
            self._write(entry, entry.action)
        except RunHistoryError as exc:
            self._seen.clear()  # nobody was seen as long as it is not written
            logger.error("The activity log could not be written: %s of %s: %s", entry.action.name,
                         f"user {entry.user.id}" if entry.user else "nobody", exc)

    def _write(self, entry: Entry, action: Action) -> None:
        user = entry.user
        once = action.view and entry.outcome is Outcome.DONE
        who = (user.id if user else None, action.name)
        if once and self._seen_before((*who, entry.target, str(entry.details))):
            return
        kind = target_id = name = None
        details = entry.details
        if entry.target:
            kind, target_id = entry.target
            if found := self.repository.target(kind, target_id):
                kind, target_id, name, known = found
                details = known | details
                # A look at one result is a look at its analysis, and the page asks for both.
                if once and entry.target[0] == "run" and self._seen_before(
                        (*who, (kind, target_id), str(entry.details))):
                    return
        self.repository.add(
            action=action.name, outcome=entry.outcome, details=details, address=entry.address,
            user_id=user.id if user else None, user_name=user.name if user else NOBODY,
            user_email=user.email if user else None, user_role=user.role if user else None,
            target_type=kind, target_id=target_id, target_name=name)

    def _seen_before(self, key: tuple) -> bool:
        now = time.monotonic()
        with self._lock:
            if len(self._seen) > 10_000:
                self._seen = {k: at for k, at in self._seen.items() if now - at < self._window}
            last = self._seen.get(key)
            if last is not None and now - last < self._window:
                return True
            self._seen[key] = now
            return False
