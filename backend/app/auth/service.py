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

from app.teams.scope import FIRST_TEAM

from .models import Invitation, Role, User
from .password_rules import password_problem
from .passwords import hash_password, hash_token, new_token, verify_password
from .repository import UserRepository
from .throttle import AttemptThrottle

logger = logging.getLogger(__name__)

LINK_LIFETIME = dt.timedelta(days=7)

# Wrong passwords within ATTEMPT_WINDOW. The first limit stops a guesser and leaves the owner of
# the account, who sits elsewhere, able to log in; the second holds when guesses come from many
# addresses; the third when one address tries many accounts.
ATTEMPT_WINDOW = dt.timedelta(minutes=15)
MAX_PER_ACCOUNT_AND_ADDRESS = 5
MAX_PER_ACCOUNT = 20
MAX_PER_ADDRESS = 50


class AuthError(Exception):
    """The message is written for the person who reads it."""


class WrongCredentialsError(AuthError):
    """user_id: whose password it was not, for the activity log; the answer must not say it."""

    def __init__(self, message: str, user_id: UUID | None = None):
        super().__init__(message)
        self.user_id = user_id


class WeakPasswordError(AuthError):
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
    """session_idle: a browser that is not used for this long is logged out; session_max: every browser is.

    address: where a request comes from, for the limits of wrong passwords and the log.
    """

    def __init__(self, users: UserRepository, setup_code: str | None, *,
                 session_idle: dt.timedelta = dt.timedelta(days=7), session_max: dt.timedelta = dt.timedelta(days=30)):
        self.users = users
        self._setup_code = setup_code or None
        self.session_max = session_max
        self._session_idle = session_idle
        self._throttle = AttemptThrottle(ATTEMPT_WINDOW.total_seconds())
        self._no_password = hash_password(new_token())  # checked for unknown addresses, see login()

    # -- sessions ------------------------------------------------------------------

    def login(self, email: str, password: str, address: str = "") -> tuple[User, str]:
        """The user and the secret for the session cookie."""
        attempt = self._count_attempt(email, address)
        found = self.users.credentials(email)
        # An unknown address costs the same time and gives the same answer as a wrong password,
        # so nobody can find out who has an account.
        if not verify_password(password, found[1] if found else self._no_password) or not found:
            logger.warning("Failed login of %s from %s", f"user {found[0]}" if found else "an unknown address", address)
            raise WrongCredentialsError("The e-mail address or the password is not right.", found[0] if found else None)
        self._throttle.take_back(attempt)
        logger.info("User %s logged in from %s", found[0], address)
        return self._open_session(found[0])

    def user_of(self, session_token: str | None) -> User | None:
        return self.users.user_of_session(hash_token(session_token), self._session_idle) if session_token else None

    def logout(self, session_token: str | None) -> None:
        if session_token:
            self.users.end_session(hash_token(session_token))

    def change_password(self, user: User, current: str, new: str, address: str = "") -> tuple[User, str]:
        """Ends every session of the user and opens a new one for this browser."""
        attempt = self._count_attempt(user.email, address)
        found = self.users.credentials(user.email)
        if not found or not verify_password(current, found[1]):
            logger.warning("User %s gave a wrong current password", user.id)
            raise WrongCredentialsError("The current password is not right.")
        self._throttle.take_back(attempt)
        _check_password(new, user.name, user.email)
        self.users.set_password(user.id, hash_password(new))
        logger.info("User %s changed the password", user.id)
        return self._open_session(user.id)

    # -- the first owner -----------------------------------------------------------

    def setup_state(self) -> SetupState:
        if self.users.has_owner():
            return SetupState.DONE
        return SetupState.NEEDED if self._setup_code else SetupState.NO_CODE

    def set_up(self, code: str, email: str, name: str, password: str, address: str = "") -> tuple[User, str]:
        attempt = self._count_attempt("setup", address)
        if self._setup_code is None or not hmac.compare_digest(code.encode(), self._setup_code.encode()):
            logger.warning("Wrong setup code from %s", address)
            raise WrongCredentialsError("The setup code is not right.")
        self._throttle.take_back(attempt)
        _check_password(password, name, email)
        owner = self.users.create_first_owner(email, name, hash_password(password))
        if owner is None:
            raise WrongCredentialsError("The first owner exists already. Log in instead.")
        logger.info("User %s is the first owner", owner.id)
        return self._open_session(owner.id)

    # -- people --------------------------------------------------------------------

    def invite(self, email: str, name: str, role: Role, team_id: UUID = FIRST_TEAM) -> Invitation:
        user = self.users.create(email, name, role, team_id)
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
        user = self.user_of_link(token)  # a wrong link must not cost a password hash
        _check_password(password, user.name, user.email)
        user_id = self.users.use_link(hash_token(token), hash_password(password))
        if user_id is None:
            raise LinkNotValidError("This link was used already. Log in with your password.")
        logger.info("User %s chose a password", user_id)
        return self._open_session(user_id)

    def update(self, user_id: UUID, *, name: str | None = None, role: Role | None = None,
               active: bool | None = None, team_id: UUID | None = None) -> User:
        user = self.users.update(user_id, name=name, role=role, active=active, team_id=team_id)
        if user is None:
            raise LastOwnerError("This is the only owner. Make somebody else an owner first.")
        logger.info("User %s is now %s, %s", user.id, user.role, "active" if user.active else "switched off")
        return user

    # -- helpers -------------------------------------------------------------------

    def _open_session(self, user_id: UUID) -> tuple[User, str]:
        token = new_token()
        return self.users.add_session(user_id, hash_token(token), self.session_max), token

    def _count_attempt(self, account: str, address: str) -> dict[str, int]:
        limits = {
            f"account {account} from {address}": MAX_PER_ACCOUNT_AND_ADDRESS,
            f"account {account}": MAX_PER_ACCOUNT,
            f"address {address}": MAX_PER_ADDRESS,
        }
        wait = self._throttle.attempt(limits)
        if wait:
            logger.warning("Too many tries to log in or set up from %s", address)
            raise TooManyAttemptsError(wait)
        return limits


def _check_password(password: str, *personal: str) -> None:
    if problem := password_problem(password, *personal):
        raise WeakPasswordError(problem)
