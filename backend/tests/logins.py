"""Log in as somebody in a test, without a password: scrypt is slow on purpose."""

import datetime as dt
import uuid

from app.auth import AuthService, Role
from app.auth.passwords import hash_token, new_token
from app.teams import FIRST_TEAM


def cookie(client, role: Role = Role.MEMBER, team_id: uuid.UUID | str = FIRST_TEAM) -> dict[str, str]:
    """The header of a new user with this role and team, for requests of `client`."""
    auth: AuthService = client.app.state.auth
    user = auth.users.create(f"{uuid.uuid4().hex}@test.example", f"Test {role}", role, uuid.UUID(str(team_id)))
    token = new_token()
    auth.users.add_session(user.id, hash_token(token), dt.timedelta(hours=1))
    return {"Cookie": f"session={token}"}
