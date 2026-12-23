"""Users and roles. Hashes never leave the repository and the service: no model here has one."""

import datetime as dt
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class Role(StrEnum):
    """Each role may do everything the roles before it may."""

    VIEWER = "viewer"  # looks at everything, filters for themselves, exports
    MEMBER = "member"  # asks, approves plans and SQL, uploads files, builds dashboards
    OWNER = "owner"  # also decides who has access

    def includes(self, needed: "Role") -> bool:
        order = list(Role)
        return order.index(self) >= order.index(needed)


class User(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    name: str
    role: Role
    active: bool
    has_password: bool  # false: invited, has not opened the link yet
    link_expires_at: dt.datetime | None  # the open invitation or "new password" link
    created_at: dt.datetime
    last_login_at: dt.datetime | None


class Invitation(BaseModel):
    """A one-time link for a person. The token is shown once: only its hash is stored."""

    user: User
    token: str
