"""Log in, log out, choose a password.

A login gives the browser a random secret in a cookie, and the server keeps its hash with
the user's id (app.sessions). The browser sends the cookie with every request by itself,
event streams and downloads included. HttpOnly: no JavaScript can read it. SameSite=Lax
and forbid_cross_site (deps.py): another website cannot act with it.
"""

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.audit import Entry
from app.auth import (
    AuthError,
    AuthService,
    LinkNotValidError,
    Role,
    SetupState,
    TooManyAttemptsError,
    User,
    WeakPasswordError,
    WrongCredentialsError,
)

from .deps import ActivityDep, AuthServiceDep, ClientAddress, CurrentUser, SettingsDep, granted_role, session_cookie
from .schemas import LinkAccept, LinkCheck, LinkedPerson, LoginRequest, PasswordChange, SessionInfo, SetupRequest

router = APIRouter(prefix="/auth", tags=["auth"])

LOGIN = {401: {"description": "Wrong address, password or code."}, 429: {"description": "Too many tries; see Retry-After."}}


@router.get("/session", response_model=SessionInfo)
def get_session(settings: SettingsDep, auth: AuthServiceDep, user: CurrentUser) -> SessionInfo:
    """Who is logged in, and what this browser may do. The first request of the web interface."""
    role = granted_role(settings, user)
    return SessionInfo(
        user=user,
        can_view=role is not None,
        can_work=role is not None and role.includes(Role.MEMBER),
        can_manage=user is not None and user.role is Role.OWNER,
        login=settings.access_mode != "open",
        setup=SetupState.DONE if user or settings.access_mode == "open" else auth.setup_state(),
    )


@router.post("/login", response_model=User, responses=LOGIN)
def login(body: LoginRequest, request: Request, response: Response, auth: AuthServiceDep,
          address: ClientAddress, entry: ActivityDep) -> User:
    try:
        return _start(request, response, auth, entry, auth.login(body.email, body.password, address))
    except AuthError as exc:
        _refused(entry, auth, exc)
        raise _http_error(exc) from None


@router.post("/setup", response_model=User, status_code=status.HTTP_201_CREATED, responses=LOGIN)
def set_up(body: SetupRequest, request: Request, response: Response, auth: AuthServiceDep,
           address: ClientAddress, entry: ActivityDep) -> User:
    """Create the first owner with the setup code of the server (SETUP_CODE), and log in."""
    try:
        return _start(request, response, auth, entry,
                      auth.set_up(body.code, body.email, body.name, body.password, address))
    except AuthError as exc:
        _refused(entry, auth, exc)
        raise _http_error(exc) from None


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, auth: AuthServiceDep, user: CurrentUser, entry: ActivityDep) -> Response:
    if user is None:
        entry.skip()
    auth.logout(request.cookies.get(session_cookie(request)))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(session_cookie(request), path="/", httponly=True, samesite="lax",
                           secure=request.url.scheme == "https")
    return response


@router.post("/password", response_model=User, responses=LOGIN)
def change_password(body: PasswordChange, request: Request, response: Response, auth: AuthServiceDep,
                    user: CurrentUser, address: ClientAddress, entry: ActivityDep) -> User:
    """Change your own password. Your other browsers are logged out."""
    if user is None:
        raise HTTPException(status_code=401, detail="Log in first.")
    try:
        return _start(request, response, auth, entry,
                      auth.change_password(user, body.current, body.password, address))
    except AuthError as exc:
        _refused(entry, auth, exc)
        # 422, not 401: the person is logged in, only the old password is wrong.
        raise (HTTPException(422, str(exc)) if isinstance(exc, WrongCredentialsError) else _http_error(exc)) from None


@router.post("/link", response_model=LinkedPerson, responses={404: {"description": "The link does not work (any more)."}})
def check_link(body: LinkCheck, auth: AuthServiceDep) -> LinkedPerson:
    """Whose link is this? The token is in the body, so it does not end up in access logs."""
    try:
        user = auth.user_of_link(body.token)
    except AuthError as exc:
        raise _http_error(exc) from None
    return LinkedPerson(name=user.name, email=user.email, invited=not user.has_password)


@router.post("/link/accept", response_model=User, responses={404: {"description": "The link does not work (any more)."}})
def accept_link(body: LinkAccept, request: Request, response: Response, auth: AuthServiceDep,
                entry: ActivityDep) -> User:
    """Choose a password with a one-time link, and log in."""
    try:
        return _start(request, response, auth, entry, auth.accept_link(body.token, body.password))
    except AuthError as exc:
        raise _http_error(exc) from None


def _start(request: Request, response: Response, auth: AuthService, entry: Entry, opened: tuple[User, str]) -> User:
    """Put the new session into the cookie, and end the one this browser had."""
    user, token = opened
    entry.user = user  # who this browser is from now on
    name = session_cookie(request)
    auth.logout(request.cookies.get(name))
    response.set_cookie(
        name, token, max_age=int(auth.session_max.total_seconds()), path="/", httponly=True, samesite="lax",
        secure=request.url.scheme == "https",  # uvicorn --proxy-headers: what the browser used, not the proxy
    )
    return user


def _refused(entry: Entry, auth: AuthService, exc: AuthError) -> None:
    """A wrong password or code is in the activity log, with the person when the account exists.

    The address somebody typed is not: people type a password into the wrong field. A password
    that is too weak or a dead link is no attempt to get in, and a try during the pause after
    too many is not checked at all (app/auth/throttle.py): the tries before it are here.
    """
    if isinstance(exc, WrongCredentialsError):
        entry.refuse(str(exc))
        if exc.user_id:
            entry.user = auth.users.get(exc.user_id)
        elif entry.user is None:
            entry.add(account="No account with this address")


def _http_error(exc: AuthError) -> HTTPException:
    if isinstance(exc, TooManyAttemptsError):
        return HTTPException(429, str(exc), headers={"Retry-After": str(exc.wait_seconds)})
    if isinstance(exc, WeakPasswordError):
        return HTTPException(422, str(exc))
    return HTTPException(404 if isinstance(exc, LinkNotValidError) else 401, str(exc))
