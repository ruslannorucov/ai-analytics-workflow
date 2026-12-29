"""Teams: groups of people with their own analyses, dashboards, files and data sources (docs/teams.md)."""

from .repository import Team, TeamExistsError, TeamNotFoundError, TeamRepository
from .scope import FIRST_TEAM, Scope, current_scope, enter, every_team, in_this_scope, working_for

__all__ = [
    "FIRST_TEAM",
    "Scope",
    "Team",
    "TeamExistsError",
    "TeamNotFoundError",
    "TeamRepository",
    "current_scope",
    "enter",
    "every_team",
    "in_this_scope",
    "working_for",
]
