"""Passwords, the throttle, and the rules of app/auth, without HTTP."""

import datetime as dt
import uuid

import pytest
from sqlalchemy import text

from app.auth import (
    AuthService,
    LastOwnerError,
    LinkNotValidError,
    Role,
    SetupState,
    TooManyAttemptsError,
    UserExistsError,
    UserNotFoundError,
    UserRepository,
    UserSwitchedOffError,
    WeakPasswordError,
    WrongCredentialsError,
)
from app.auth.password_rules import password_problem
from app.auth.passwords import hash_password, hash_token, new_token, verify_password
from app.auth import service
from app.auth.throttle import AttemptThrottle

PASSWORD = "correct horse battery"
CODE = "setup-code-of-the-test"


def address() -> str:
    return f"{uuid.uuid4().hex}@test.example"


@pytest.fixture
def auth(repository):
    return AuthService(UserRepository(repository.transaction), setup_code=CODE)


@pytest.fixture
def no_owner(repository):
    """The state of a new installation. Never on a database where a real person is an owner."""
    with repository.transaction() as conn:
        if conn.execute(text("SELECT 1 FROM app.users WHERE role = 'owner' AND email NOT LIKE '%@test.example'")).first():
            pytest.skip("this database has a real owner")
        conn.execute(text("UPDATE app.users SET active = false WHERE role = 'owner'"))


def person(auth, role=Role.MEMBER):
    """Invited, and with a password."""
    invitation = auth.invite(address(), "Test person", role)
    return auth.accept_link(invitation.token, PASSWORD)[0]


# -- passwords and tokens ---------------------------------------------------------------


def test_password_hashes():
    stored = hash_password(PASSWORD)
    assert PASSWORD not in stored and stored != hash_password(PASSWORD)  # salted
    assert verify_password(PASSWORD, stored) and not verify_password(PASSWORD + " ", stored)
    assert verify_password("şifrə çox uzundur", hash_password("şifrə çox uzundur"))


def test_an_older_hash_with_other_parameters_still_works():
    import base64
    import hashlib

    key = hashlib.scrypt(b"old", salt=b"salt", n=1024, r=8, p=1, dklen=32)
    stored = f"scrypt$1024$8$1${base64.b64encode(b'salt').decode()}${base64.b64encode(key).decode()}"
    assert verify_password("old", stored) and not verify_password("new", stored)


def test_the_throttle_counts_per_key_and_forgets():
    now = [0.0]
    throttle = AttemptThrottle(60, clock=lambda: now[0])
    a, b = {"a": 2}, {"b": 2}
    assert [throttle.attempt(a) for _ in range(3)] == [0, 0, 60]
    assert throttle.attempt(b) == 0
    now[0] = 45
    assert throttle.attempt(a) == 15
    now[0] = 61
    assert throttle.attempt(a) == 0
    throttle.take_back(a)  # a right password does not count
    assert [throttle.attempt(a) for _ in range(3)] == [0, 0, 60]


def test_a_try_counts_under_every_key():
    throttle = AttemptThrottle(60, clock=lambda: 0.0)
    assert [throttle.attempt({"person": 5, f"address {n}": 1}) for n in (1, 1, 2, 3)] == [0, 60, 0, 0]
    assert throttle.attempt({"person": 3, "address 4": 1}) == 60 and throttle.attempt({"address 4": 1}) == 0


@pytest.mark.parametrize("password, refused", [
    ("fourteen chars", "at least 15"),
    ("123456789123456789", "Many people"),
    ("1Q2W3E4R5T6Y7U8I9O0P", "Many people"),
    ("7777777777777777777777", "repeats"),
    ("baku!baku!baku!baku!", "repeats"),
    ("AI-Analytics2026", "almost your name"),
    ("ruslan.test2026", "almost your name"),
    ("ruslan has three green bicycles", None),
    ("correct horse battery", None),
    ("şəhərdə yağış yağır bu gün", None),
    ("    a quiet place    ", None),
])
def test_which_passwords_are_refused(password, refused):
    problem = password_problem(password, "Ruslan Test", "ruslan.test@example.com")
    assert (refused is None and problem is None) or refused in problem


def test_the_list_of_common_passwords_is_long_enough():
    """OWASP ASVS 6.2.4: at least the top 3000 that have the length we ask for."""
    from app.auth.password_rules import _common_passwords

    assert sum(len(password) >= 15 for password in _common_passwords()) >= 3000


def test_roles_build_on_each_other():
    assert Role.OWNER.includes(Role.MEMBER) and Role.MEMBER.includes(Role.VIEWER) and Role.VIEWER.includes(Role.VIEWER)
    assert not Role.VIEWER.includes(Role.MEMBER) and not Role.MEMBER.includes(Role.OWNER)


# -- logging in -------------------------------------------------------------------------


def test_login_and_logout(auth):
    user = person(auth)
    assert user.last_login_at is not None
    again, token = auth.login(user.email, PASSWORD)
    assert again.id == user.id and auth.user_of(token).email == user.email
    auth.logout(token)
    assert auth.user_of(token) is None and auth.user_of(None) is None and auth.user_of("made up") is None


def test_wrong_password_and_unknown_address_look_the_same(auth):
    user = person(auth)
    with pytest.raises(WrongCredentialsError) as wrong:
        auth.login(user.email, "not the password")
    with pytest.raises(WrongCredentialsError) as unknown:
        auth.login(address(), PASSWORD)
    assert str(wrong.value) == str(unknown.value)


def test_guessing_is_stopped_even_with_the_right_password(auth):
    user = person(auth)
    for _ in range(5):
        with pytest.raises(WrongCredentialsError):
            auth.login(user.email, "a guess")
    with pytest.raises(TooManyAttemptsError) as stopped:
        auth.login(user.email, PASSWORD)
    assert "15 minutes" in str(stopped.value)


def test_a_guesser_elsewhere_does_not_lock_the_person_out(auth):
    user = person(auth)
    for _ in range(5):
        with pytest.raises(WrongCredentialsError):
            auth.login(user.email, "a guess", "192.0.2.1")
    with pytest.raises(TooManyAttemptsError):
        auth.login(user.email, "a guess", "192.0.2.1")
    auth.login(user.email, PASSWORD, "192.0.2.2")


def test_guesses_from_many_addresses_and_for_many_people_are_stopped(auth):
    email = address()
    auth.users.credentials = lambda _: None  # nobody has this address; no need to wait for scrypt each time
    service.verify_password, original = (lambda *_: False), service.verify_password
    try:
        for n in range(20):
            with pytest.raises(WrongCredentialsError):
                auth.login(email, "a guess", f"192.0.2.{n}")
        with pytest.raises(TooManyAttemptsError):
            auth.login(email, "a guess", "192.0.2.99")
        for _ in range(50):
            with pytest.raises(WrongCredentialsError):
                auth.login(address(), "a guess", "198.51.100.1")
        with pytest.raises(TooManyAttemptsError):
            auth.login(address(), "a guess", "198.51.100.1")
    finally:
        service.verify_password = original


def test_a_weak_password_is_refused_everywhere(auth):
    invitation = auth.invite(address(), "Aysel", Role.VIEWER)
    with pytest.raises(WeakPasswordError):
        auth.accept_link(invitation.token, "123456789123456789")
    user, _ = auth.accept_link(invitation.token, PASSWORD)  # the link was not used up
    with pytest.raises(WeakPasswordError):
        auth.change_password(user, PASSWORD, "123456789123456789")
    auth.login(user.email, PASSWORD)


def test_a_session_that_is_not_used_ends(auth, repository):
    user = person(auth)
    _, token = auth.login(user.email, PASSWORD)

    def last_used(days):
        with repository.transaction() as conn:
            conn.execute(text("UPDATE app.sessions SET last_used_at = now() - :age WHERE token_hash = :hash"),
                         {"age": dt.timedelta(days=days), "hash": hash_token(token)})

    last_used(days=6)
    assert auth.user_of(token)  # which counts as a use
    with repository.transaction() as conn:
        age = conn.execute(text("SELECT now() - last_used_at FROM app.sessions WHERE token_hash = :hash"),
                           {"hash": hash_token(token)}).scalar_one()
    assert age < dt.timedelta(minutes=1)
    last_used(days=8)
    assert auth.user_of(token) is None


def test_the_tables_hold_no_secret(auth, repository):
    user = person(auth)
    _, token = auth.login(user.email, PASSWORD)
    link = auth.new_link(user.id).token
    with repository.transaction() as conn:
        stored = " ".join(str(conn.execute(text(f"SELECT * FROM app.{table}")).all())
                          for table in ("users", "sessions", "user_links"))
    assert hash_token(token) in stored and hash_token(link) in stored
    assert token not in stored and link not in stored and PASSWORD not in stored


def test_an_old_session_ends(auth):
    user = person(auth)
    auth.users.add_session(user.id, hash_token("old"), dt.timedelta(seconds=-1))
    assert auth.user_of("old") is None


def test_changing_the_password_logs_the_other_browsers_out(auth):
    user = person(auth)
    _, other = auth.login(user.email, PASSWORD)
    with pytest.raises(WrongCredentialsError):
        auth.change_password(user, "not the password", "a new password of mine")
    assert auth.user_of(other)
    _, mine = auth.change_password(user, PASSWORD, "a new password of mine")
    assert auth.user_of(mine) and auth.user_of(other) is None
    with pytest.raises(WrongCredentialsError):
        auth.login(user.email, PASSWORD)


# -- links ------------------------------------------------------------------------------


def test_an_invitation_works_once(auth):
    invitation = auth.invite(address(), "Aysel", Role.VIEWER)
    assert not invitation.user.has_password and invitation.user.link_expires_at
    assert auth.user_of_link(invitation.token).name == "Aysel"
    user, token = auth.accept_link(invitation.token, PASSWORD)
    assert user.has_password and user.role is Role.VIEWER and auth.user_of(token).id == user.id
    assert user.link_expires_at is None
    with pytest.raises(LinkNotValidError):
        auth.accept_link(invitation.token, "somebody else's")
    with pytest.raises(UserExistsError):
        auth.invite(user.email, "Again", Role.OWNER)


def test_a_new_link_replaces_the_password_and_the_earlier_link(auth):
    user = person(auth)
    first, second = auth.new_link(user.id), auth.new_link(user.id)
    with pytest.raises(LinkNotValidError):
        auth.user_of_link(first.token)
    auth.login(user.email, PASSWORD)  # the old password works until the link is used
    _, old = auth.login(user.email, PASSWORD)
    auth.accept_link(second.token, "a new password of mine")
    assert auth.user_of(old) is None
    auth.login(user.email, "a new password of mine")


def test_an_old_link_does_not_work(auth):
    invitation = auth.invite(address(), "Late", Role.MEMBER)
    token = new_token()
    auth.users.put_link(invitation.user.id, hash_token(token), dt.timedelta(seconds=-1))
    with pytest.raises(LinkNotValidError):
        auth.accept_link(token, PASSWORD)


# -- managing people --------------------------------------------------------------------


def test_switching_somebody_off(auth):
    user = person(auth)
    _, token = auth.login(user.email, PASSWORD)
    link = auth.new_link(user.id).token
    assert not auth.update(user.id, active=False).active
    assert auth.user_of(token) is None
    with pytest.raises(LinkNotValidError):
        auth.accept_link(link, PASSWORD)
    with pytest.raises(WrongCredentialsError):
        auth.login(user.email, PASSWORD)
    with pytest.raises(UserSwitchedOffError):
        auth.new_link(user.id)
    auth.update(user.id, active=True)
    auth.login(user.email, PASSWORD)


def test_a_new_role_counts_at_once(auth):
    user = person(auth)
    _, token = auth.login(user.email, PASSWORD)
    auth.update(user.id, role=Role.VIEWER, name="New name")
    now = auth.user_of(token)
    assert (now.role, now.name) == (Role.VIEWER, "New name")
    with pytest.raises(UserNotFoundError):
        auth.update(uuid.uuid4(), role=Role.OWNER)


def test_the_last_owner_stays(auth, no_owner):
    owner = person(auth, Role.OWNER)
    auth.invite(address(), "Has not opened the link", Role.OWNER)
    for change in ({"role": Role.MEMBER}, {"active": False}):
        with pytest.raises(LastOwnerError):
            auth.update(owner.id, **change)
    assert auth.update(owner.id, name="Renamed").role is Role.OWNER
    person(auth, Role.OWNER)
    assert auth.update(owner.id, role=Role.MEMBER).role is Role.MEMBER


# -- the first owner --------------------------------------------------------------------


def test_the_setup_code_works_until_there_is_an_owner(auth, no_owner):
    assert auth.setup_state() is SetupState.NEEDED
    with pytest.raises(WrongCredentialsError):
        auth.set_up("not the code", address(), "Ruslan", PASSWORD)
    owner, token = auth.set_up(CODE, address(), "Ruslan", PASSWORD)
    assert owner.role is Role.OWNER and auth.user_of(token).id == owner.id
    assert auth.setup_state() is SetupState.DONE
    with pytest.raises(WrongCredentialsError, match="exists already"):
        auth.set_up(CODE, address(), "Somebody", PASSWORD)


def test_without_a_code_nobody_becomes_the_owner(repository, no_owner):
    for code in (None, ""):
        auth = AuthService(UserRepository(repository.transaction), setup_code=code)
        assert auth.setup_state() is SetupState.NO_CODE
        with pytest.raises(WrongCredentialsError):
            auth.set_up("", address(), "Somebody", PASSWORD)


def test_an_owner_who_lost_the_password_is_set_up_again(auth, no_owner, repository):
    """docs/deployment.md: clear the password in the database, then use the setup code."""
    owner, token = auth.set_up(CODE, address(), "Ruslan", PASSWORD)
    with repository.transaction() as conn:
        conn.execute(text("UPDATE app.users SET password_hash = NULL WHERE id = :id"), {"id": owner.id})
    assert auth.setup_state() is SetupState.NEEDED
    again, _ = auth.set_up(CODE, owner.email, "Ruslan", "a new password of mine")
    assert again.id == owner.id and auth.user_of(token) is None
