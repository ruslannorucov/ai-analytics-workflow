"""Rows of the activity log, as the page and the Excel file read them."""

import datetime as dt
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

from .actions import ACTIONS


class Outcome(StrEnum):
    DONE = "done"
    REFUSED = "refused"  # not allowed, or a wrong password
    FAILED = "failed"  # an error of the server; some of it may have happened


class ActivityRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: dt.datetime
    user_id: UUID | None = Field(description="null: nobody was logged in, or the platform did it itself.")
    user_name: str
    user_email: str | None
    user_role: str | None
    action: str
    outcome: Outcome
    target_type: str | None
    target_id: str | None
    target_name: str | None
    details: dict[str, Any]
    address: str | None

    @computed_field
    @property
    def label(self) -> str:
        """What a person reads for `action`."""
        return ACTIONS[self.action].label if self.action in ACTIONS else self.action


class ActivityFilter(BaseModel):
    """Which rows. Everything that is set must be true."""

    since: dt.datetime | None = None
    until: dt.datetime | None = None  # not included
    user_id: UUID | None = None
    area: str | None = None
    text: str | None = None


class ActivityPage(BaseModel):
    items: list[ActivityRecord]
    more: bool = Field(description="There are older ones: ask again with before_id = the id of the last one.")
