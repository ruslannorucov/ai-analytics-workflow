"""Logins and roles: who is asking, and what may they do?

The API asks this package at every request (app/api/deps.py). It knows nothing about HTTP.
Users live in the platform's own database, so it also works on a customer's own server.
"""

from .models import Invitation, Role, User
from .password_rules import MIN_PASSWORD_LENGTH
from .repository import UserExistsError, UserNotFoundError, UserRepository, UserSwitchedOffError
from .service import (
    AuthError,
    AuthService,
    LastOwnerError,
    LinkNotValidError,
    SetupState,
    TooManyAttemptsError,
    WeakPasswordError,
    WrongCredentialsError,
)

__all__ = [
    "AuthError",
    "AuthService",
    "Invitation",
    "LastOwnerError",
    "LinkNotValidError",
    "MIN_PASSWORD_LENGTH",
    "Role",
    "SetupState",
    "TooManyAttemptsError",
    "User",
    "UserExistsError",
    "UserNotFoundError",
    "UserRepository",
    "UserSwitchedOffError",
    "WeakPasswordError",
    "WrongCredentialsError",
]
