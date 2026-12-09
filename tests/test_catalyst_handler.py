"""The Catalyst entry point: health check, secret check, input check (no network)."""
import importlib.util
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

MAIN = Path(__file__).resolve().parents[1] / "deploy" / "catalyst" / "main.py"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ROUTER_SHARED_SECRET", "s3cret")
    spec = importlib.util.spec_from_file_location("catalyst_main", MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    app = flask.Flask("t")
    app.add_url_rule("/", "root", lambda: mod.handler(flask.request), methods=["GET", "POST"])
    app.add_url_rule("/<path:p>", "any", lambda p: mod.handler(flask.request), methods=["GET", "POST"])
    return app.test_client()


def test_health(client):
    assert client.get("/").get_json()["status"] == "ok"


def test_requires_secret(client):
    assert client.post("/run", json={"query": "x"}).status_code == 401
    assert client.post("/run", json={"query": "x"}, headers={"X-Router-Key": "wrong"}).status_code == 401


def test_requires_query(client):
    assert client.post("/run", json={}, headers={"X-Router-Key": "s3cret"}).status_code == 400


def test_unknown_path(client):
    assert client.post("/other", json={}).status_code == 404
