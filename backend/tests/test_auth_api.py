"""Logins over HTTP, and: which role reaches which route?"""

import re
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth import Role
from app.config import load_settings
from app.main import create_app
from logins import cookie
from test_auth import CODE, PASSWORD, address, no_owner  # noqa: F401  (fixture)

# Reachable without a login: the health check of the hosting, and the login itself.
PUBLIC = {
    ("GET", "/health"), ("GET", "/auth/session"), ("POST", "/auth/login"), ("POST", "/auth/setup"), ("POST", "/auth/logout"),
    ("POST", "/auth/link"), ("POST", "/auth/link/accept"), ("POST", "/auth/password"),
}
# Requests with a body or a daily duty that change nothing people made: a viewer's page sends them.
FOR_VIEWERS = {
    ("POST", "/dashboards/period"), ("POST", "/dashboards/{dashboard_id}/filtered"),
    ("POST", "/dashboards/{dashboard_id}/refresh"), ("POST", "/dashboards/{dashboard_id}/insights"),
}
FOR_OWNERS = ("/users", "/teams", "/audit", "/datasets/personal-data")


@pytest.fixture(scope="module")
def client(repository):
    with TestClient(create_app(load_settings(access_mode="private", setup_code=CODE))) as made:
        yield made


@pytest.fixture(autouse=True)
def nobody_logged_in(client):
    client.cookies.clear()


def routes(client):
    """Every route of the API with an address that finds nothing."""
    values = {"message_id": "1", "item_id": "1", "export_format": "pdf"}
    found = []
    for route, methods in client.app.openapi()["paths"].items():
        path = re.sub(r"\{(\w+)\}", lambda name: values.get(name[1], str(uuid.uuid4())), route)
        found += [(method.upper(), route, path) for method in methods]
    assert len(found) > 50
    return found


# -- who reaches what -------------------------------------------------------------------


def test_nothing_is_open_without_a_login(client):
    opened = {(method, route) for method, route, path in routes(client) if client.request(method, path).status_code != 401}
    # Without a body the public routes answer 422; /auth/password asks for a login itself, after its body.
    assert opened == PUBLIC


def test_a_viewer_only_looks(client):
    viewer = cookie(client, Role.VIEWER)
    for method, route, path in routes(client):
        if (method, route) in PUBLIC:
            continue
        status = client.request(method, path, headers=viewer).status_code
        looks = (method == "GET" and not route.startswith(FOR_OWNERS)) or (method, route) in FOR_VIEWERS
        assert (status != 403) == looks, (method, route, status)
    for action in ("refresh", "insights"):
        assert client.post(f"/dashboards/{uuid.uuid4()}/{action}?force=true", headers=viewer).status_code == 403


def test_a_member_works_but_does_not_manage_people(client):
    member = cookie(client, Role.MEMBER)
    for method, route, path in routes(client):
        if (method, route) not in PUBLIC:
            status = client.request(method, path, headers=member).status_code
            assert (status == 403) == route.startswith(FOR_OWNERS), (method, route, status)


def test_public_view_lets_everybody_look(repository):
    with TestClient(create_app(load_settings(access_mode="public_view"))) as open_client:
        assert open_client.get("/analyses").status_code == 200
        assert open_client.post("/analyses", json={"brief": "Why?"}).status_code == 401
        assert open_client.get("/users").status_code == 401
        session = open_client.get("/auth/session").json()
        assert (session["can_view"], session["can_work"], session["user"]) == (True, False, None)


def test_the_default_is_private(monkeypatch):
    monkeypatch.delenv("ACCESS_MODE")
    assert load_settings(_env_file=None, analytics_database_url="postgresql://a:b@h/d",
                         app_database_url="postgresql://a:b@h/d").access_mode == "private"


def test_the_old_name_of_the_setup_code(monkeypatch):
    urls = {"analytics_database_url": "postgresql://a:b@h/d", "app_database_url": "postgresql://a:b@h/d"}
    monkeypatch.setenv("DEMO_ACCESS_CODE", "the-old-code")
    assert load_settings(_env_file=None, **urls).setup_code.get_secret_value() == "the-old-code"
    monkeypatch.setenv("SETUP_CODE", "the-new-code")
    assert load_settings(_env_file=None, **urls).setup_code.get_secret_value() == "the-new-code"


# -- the way of a new installation ------------------------------------------------------


def test_from_the_setup_code_to_a_second_person(client, no_owner):  # noqa: F811
    session = client.get("/auth/session").json()
    assert (session["user"], session["can_view"], session["setup"]) == (None, False, "needed")
    owner = {"code": CODE, "email": f" {address().upper()} ", "name": "  Ruslan ", "password": PASSWORD}
    assert client.post("/auth/setup", json={**owner, "code": "wrong"}).status_code == 401
    assert client.post("/auth/setup", json={**owner, "password": "short"}).status_code == 422
    created = client.post("/auth/setup", json=owner)
    assert created.status_code == 201 and created.json()["email"] == owner["email"].strip().lower()
    assert "HttpOnly" in created.headers["set-cookie"] and "SameSite=lax" in created.headers["set-cookie"]
    session = client.get("/auth/session").json()  # the cookie logs in
    assert session["can_manage"] and session["user"]["name"] == "Ruslan" and session["setup"] == "done"
    assert client.post("/auth/setup", json=owner).status_code == 401

    person = {"email": address(), "name": "Aysel", "role": "viewer"}
    invited = client.post("/users", json=person)
    assert invited.status_code == 201 and client.post("/users", json=person).status_code == 409
    assert client.post("/users", json={**person, "email": "not an address"}).status_code == 422
    listed = {user["email"]: user for user in client.get("/users").json()["items"]}
    assert not listed[person["email"]]["has_password"] and "token" not in str(listed) and "hash" not in str(listed)
    assert client.patch(f"/users/{session['user']['id']}", json={"role": "viewer"}).status_code == 409  # the only owner

    assert client.post("/auth/logout").status_code == 204
    assert client.get("/analyses").status_code == 401
    link = {"token": invited.json()["token"]}
    assert client.post("/auth/link", json=link).json() == {"name": "Aysel", "email": person["email"], "invited": True}
    assert client.post("/auth/link/accept", json={**link, "password": PASSWORD}).status_code == 200
    assert client.get("/analyses").status_code == 200 and client.get("/users").status_code == 403
    assert client.post("/auth/link", json=link).status_code == 404

    change = {"current": "not the password", "password": "another password"}
    assert client.post("/auth/password", json=change).status_code == 422
    assert client.post("/auth/password", json={**change, "current": PASSWORD}).status_code == 200
    assert client.get("/auth/session").json()["user"]["name"] == "Aysel"
    client.post("/auth/logout")
    assert client.post("/auth/password", json=change).status_code == 401
    assert client.post("/auth/login", json={"email": person["email"], "password": PASSWORD}).status_code == 401
    assert client.post("/auth/login", json={"email": person["email"], "password": "another password"}).status_code == 200


def test_too_many_tries(client):
    body = {"email": address(), "password": "a guess"}
    assert [client.post("/auth/login", json=body).status_code for _ in range(6)] == [401] * 5 + [429]
    assert int(client.post("/auth/login", json=body).headers["retry-after"]) > 800


def test_people_are_managed_by_id(client):
    owner = cookie(client, Role.OWNER)
    person = client.post("/users", json={"email": address(), "name": "Kamran", "role": "member"}, headers=owner).json()
    url = f"/users/{person['user']['id']}"
    assert client.patch(url, json={"role": "viewer"}, headers=owner).json()["role"] == "viewer"
    assert client.patch(url, json={"role": "king"}, headers=owner).status_code == 422
    renewed = client.post(f"{url}/link", headers=owner)
    assert renewed.status_code == 201 and renewed.json()["token"] != person["token"]
    assert client.patch(url, json={"active": False}, headers=owner).json()["active"] is False
    assert client.post(f"{url}/link", headers=owner).status_code == 409
    assert client.patch(f"/users/{uuid.uuid4()}", json={"active": False}, headers=owner).status_code == 404


# -- the cookie -------------------------------------------------------------------------


def test_the_cookie_is_secure_over_https(repository, no_owner):  # noqa: F811
    with TestClient(create_app(load_settings(setup_code=CODE, access_mode="private")),
                    base_url="https://testserver") as client:
        body = {"code": CODE, "email": address(), "name": "Ruslan", "password": PASSWORD}
        assert client.post("/auth/setup", json={**body, "password": "123456789123456789"}).status_code == 422
        created = client.post("/auth/setup", json=body)
        cookie_line = created.headers["set-cookie"]
        assert cookie_line.startswith("__Host-session=") and "Secure" in cookie_line and "Path=/" in cookie_line
        assert "max-age=31536000" in created.headers["strict-transport-security"]
        assert client.get("/analyses").status_code == 200
        first = client.cookies["__Host-session"]
        client.post("/auth/login", json={"email": body["email"], "password": PASSWORD})
        assert client.cookies["__Host-session"] != first
        client.cookies.clear()  # the session this browser had before is over
        assert client.get("/analyses", headers={"Cookie": f"__Host-session={first}"}).status_code == 401


def test_the_address_of_a_visitor_comes_from_the_header_of_the_hosting(repository):  # noqa: F811
    with TestClient(create_app(load_settings(client_ip_header="CF-Connecting-IP"))) as client:
        body = {"email": address(), "password": "a guess"}

        def tries(ip):
            return client.post("/auth/login", json=body, headers={"CF-Connecting-IP": ip}).status_code

        assert [tries("192.0.2.1") for _ in range(6)] == [401] * 5 + [429] and tries("192.0.2.2") == 401


def test_the_browser_is_told_what_a_page_may_do(client):
    for path in ("/health", "/api/health", "/analyses"):
        headers = client.get(path).headers
        assert "default-src 'self'" in headers["content-security-policy"]
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert headers["x-content-type-options"] == "nosniff" and "strict-transport-security" not in headers
    assert "default-src" not in client.get("/docs").headers["content-security-policy"]


def test_the_pages_about_the_api_can_be_off(repository):
    pages = ("/docs", "/redoc", "/openapi.json", "/api/openapi.json")
    for on in (True, False):
        with TestClient(create_app(load_settings(api_docs=on))) as client:
            assert [client.get(page).status_code for page in pages] == [200 if on else 404] * 4
            assert client.get("/health").status_code == 200


@pytest.mark.parametrize("site, status", [("cross-site", 403), ("same-site", 403), ("same-origin", 422), ("none", 422)])
def test_another_website_cannot_use_the_cookie(client, site, status):
    headers = {**cookie(client), "Sec-Fetch-Site": site}
    assert client.post("/analyses", json={}, headers=headers).status_code == status
    assert client.get("/analyses", headers=headers).status_code == 200  # a link from an e-mail opens the page
