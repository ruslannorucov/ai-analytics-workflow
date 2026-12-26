"""The people who have access. Only owners reach these routes (main.py).

No e-mail is sent: a new person or a new password is a one-time link, returned once as
`token`. The web interface makes the address from it and the owner sends it.
"""

from uuid import UUID

from fastapi import APIRouter, HTTPException, status

from app.auth import Invitation, LastOwnerError, User, UserExistsError, UserNotFoundError, UserSwitchedOffError

from .deps import ActivityDep, AuthServiceDep
from .schemas import UserCreate, UserList, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])

NOT_FOUND = {404: {"description": "No such user."}}


@router.get("", response_model=UserList)
def list_users(auth: AuthServiceDep) -> UserList:
    """Everybody, those who are switched off last."""
    return UserList(items=auth.users.list())


@router.post("", response_model=Invitation, status_code=status.HTTP_201_CREATED,
             responses={409: {"description": "There is a user with this e-mail address."}})
def invite_user(body: UserCreate, auth: AuthServiceDep, entry: ActivityDep) -> Invitation:
    try:
        invited = auth.invite(body.email, body.name, body.role)
    except UserExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    entry.about("user", invited.user.id)
    entry.add(role=invited.user.role)
    return invited


@router.patch("/{user_id}", response_model=User,
              responses={**NOT_FOUND, 409: {"description": "This is the only owner."}})
def update_user(user_id: UUID, body: UserUpdate, auth: AuthServiceDep, entry: ActivityDep) -> User:
    """Another name or role, or active=false: logged out everywhere and cannot log in."""
    try:
        before = auth.users.get(user_id)
        user = auth.update(user_id, name=body.name, role=body.role, active=body.active)
    except UserNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except LastOwnerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if before.name != user.name:
        entry.add(name=f"{before.name} → {user.name}")
    if before.role != user.role:
        entry.add(role=f"{before.role} → {user.role}")
    if before.active != user.active:
        entry.add(access="switched on" if user.active else "switched off")
    return user


@router.post("/{user_id}/link", response_model=Invitation, status_code=status.HTTP_201_CREATED,
             responses={**NOT_FOUND, 409: {"description": "The user is switched off."}})
def new_link(user_id: UUID, auth: AuthServiceDep) -> Invitation:
    """A new link: for a lost invitation or a forgotten password. The earlier one stops working."""
    try:
        return auth.new_link(user_id)
    except UserNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except UserSwitchedOffError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
