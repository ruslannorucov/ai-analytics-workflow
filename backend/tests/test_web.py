"""One address for the interface and the API (app/web.py). No database needed."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web import ApiPrefixMiddleware, mount_frontend


def make_app(dist_dir=None):
    app = FastAPI()

    @app.get("/runs")
    def runs():
        return {"route": "runs"}

    app.add_middleware(ApiPrefixMiddleware)
    mounted = mount_frontend(app, dist_dir) if dist_dir else False
    return TestClient(app), mounted


def build(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>AI Analytics Workflow</title>")
    (tmp_path / "assets" / "app.js").write_text("console.log('ok')")
    return tmp_path


def test_api_prefix_is_removed_like_the_vite_proxy():
    client, _ = make_app()
    assert client.get("/api/runs").json() == {"route": "runs"}
    assert client.get("/runs").json() == {"route": "runs"}  # still reachable without the prefix
    assert client.get("/apirun").status_code == 404  # only a whole "/api" segment is removed


def test_built_interface_is_served_after_the_api(tmp_path):
    client, mounted = make_app(build(tmp_path))
    assert mounted
    page = client.get("/")
    assert page.status_code == 200 and "AI Analytics Workflow" in page.text
    assert client.get("/assets/app.js").text == "console.log('ok')"
    assert client.get("/api/runs").json() == {"route": "runs"}  # API routes win over the files
    assert client.get("/missing.js").status_code == 404


def test_nothing_is_mounted_without_a_build(tmp_path):
    client, mounted = make_app(tmp_path)  # empty folder: no index.html
    assert not mounted
    assert client.get("/").status_code == 404
