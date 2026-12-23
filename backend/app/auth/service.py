"""What happens at a login, an invitation and a change of the password.

A person never gets a password from somebody else. The owner adds them and sends them a
one-time link; behind it they choose their own. A forgotten password is a new link.

The first owner has nobody who could invite them: whoever knows SETUP_CODE (a setting of
the server) creates that account. As soon as there is an owner, the code opens nothing.
"""

import datetime as dt
import hmac
import logging
from enum import StrEnum
from uuid import UUID

from .models import Invitation, Role, User
from .passwords import hash_password, hash_token, new_token, verify_password
from .repository import UserRepository
from .throttle import AttemptThrottle

logger = logging.getLogger(__name__)

SESSION_LIFETIME = dt.timedelta(days=30)
LINK_LIFETIME = dt.timedelta(days=7)
MAX_ATTEMPTS = 5
ATTEMPT_WINDOW = dt.timedelta(minutes=15)


class AuthError(Exception):
    """The message is written for the person who reads it."""


class WrongCredentialsError(AuthError):
    pass


class LinkNotValidError(AuthError):
    pass


class LastOwnerError(AuthError):
    pass


class TooManyAttemptsError(AuthError):
    def __init__(self, wait_seconds: int):
        minutes = -(-wait_seconds // 60)
        super().__init__(f"Too many tries. Try again in {minutes} minute{'s' if minutes != 1 else ''}.")
        self.wait_seconds = wait_seconds


class SetupState(StrEnum):
    DONE = "done"  # there is an owner
    NEEDED = "needed"  # the first owner can be created with the setup code
    NO_CODE = "no_code"  # there is no owner, and SETUP_CODE is not set on the server


class AuthService:
    def __init__(self, users: UserRepository, setup_code: str | None, throttle: AttemptThrottle | None = None):
        self.users = users
        self._setup_code = setup_code or None
        self._throttle = throttle or AttemptThrottle(MAX_ATTEMPTS, ATTEMPT_WINDOW.total_seconds())
        self._no_password = hash_password(new_token())  # checked for unknown addresses, see login()

    # -- sessions ------------------------------------------------------------------

    def login(self, email: str, password: str) -> tuple[User, str]:
        """The user and the secret for the session cookie."""
        self._count_attempt(f"login {email}")
        found = self.users.credentials(email)
        # An unknown address costs the same time and gives the same answer as a wrong password,
        # so nobody can find out who has an account.
        if not verify_password(password, found[1] if found else self._no_password) or not found:
            logger.warning("Failed login")
            raise WrongCredentialsError("The e-mail address or the password is not right.")
        self._throttle.succeeded(f"login {email}")
        return self._open_session(found[0])

    def user_of(self, session_token: str | None) -> User | None:
        return self.users.user_of_session(hash_token(session_token)) if session_token else None

    def logout(self, session_token: str | None) -> None:
        if session_token:
            self.users.end_session(hash_token(session_token))

    def change_password(self, user: User, current: str, new: str) -> tuple[User, str]:
        """Ends every session of the user and opens a new one for this browser."""
        self._count_attempt(f"login {user.email}")
        found = self.users.credentials(user.email)
        if not found or not verify_password(current, found[1]):
            raise WrongCredentialsError("The current password is not right.")
        self._throttle.succeeded(f"login {user.email}")
        self.users.set_password(user.id, hash_password(new))
        logger.info("User %s changed the password", user.id)
        return self._open_session(user.id)

    # -- the first owner -----------------------------------------------------------

    def setup_state(self) -> SetupState:
        if self.users.has_owner():
            return SetupState.DONE
        return SetupState.NEEDED if self._setup_code else SetupState.NO_CODE

    def set_up(self, code: str, email: str, name: str, password: str) -> tuple[User, str]:
        self._count_attempt("setup")
        if self._setup_code is None or not hmac.compare_digest(code.encode(), self._setup_code.encode()):
            raise WrongCredentialsError("The setup code is not right.")
        owner = self.users.create_first_owner(email, name, hash_password(password))
        if owner is None:
            raise WrongCredentialsError("The first owner exists already. Log in instead.")
        self._throttle.succeeded("setup")
        logger.info("User %s is the first owner", owner.id)
        return self._open_session(owner.id)

    # -- people --------------------------------------------------------------------

    def invite(self, email: str, name: str, role: Role) -> Invitation:
        user = self.users.create(email, name, role)
        logger.info("User %s invited as %s", user.id, role)
        return self.new_link(user.id)

    def new_link(self, user_id: UUID) -> Invitation:
        """A link to choose a (new) password. The present password works until the link is used."""
        token = new_token()
        return Invitation(user=self.users.put_link(user_id, hash_token(token), LINK_LIFETIME), token=token)

    def user_of_link(self, token: str) -> User:
        user = self.users.user_of_link(hash_token(token))
        if user is None:
            raise LinkNotValidError("This link was used already or is too old. Ask the owner for a new one.")
        return user

    def accept_link(self, token: str, password: str) -> tuple[User, str]:
        self.user_of_link(token)  # a wrong link must not cost a password hash
        user_id = self.users.use_link(hash_token(token), hash_password(password))
        if user_id is None:
            raise LinkNotValidError("This link was used already. Log in with your password.")
        logger.info("User %s chose a password", user_id)
        return self._open_session(user_id)

    def update(self, user_id: UUID, *, name: str | None = None, role: Role | None = None,
               active: bool | None = None) -> User:
        user = self.users.update(user_id, name=name, role=role, active=active)
        if user is None:
            raise LastOwnerError("This is the only owner. Make somebody else an owner first.")
        logger.info("User %s is now %s, %s", user.id, user.role, "active" if user.active else "switched off")
        return user

    # -- helpers -------------------------------------------------------------------

    def _open_session(self, user_id: UUID) -> tuple[User, str]:
        token = new_token()
        return self.users.add_session(user_id, hash_token(token), SESSION_LIFETIME), token

    def _count_attempt(self, key: str) -> None:
        wait = self._throttle.attempt(key)
        if wait:
            logger.warning("Too many tries to log in or set up")
            raise TooManyAttemptsError(wait)
