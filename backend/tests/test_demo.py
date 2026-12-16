"""Demo mode (PARITY_DEMO=1): anonymous visitors get a read-only view of
the bundled workspaces; their requests are checked but never stored."""

import json
import socket

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.demo import DEMO_USER_ID, ensure_demo_workspaces
from app.main import app
from app.models import Node, Request, User, Workspace
from app.ratelimit import limiter
from tests.conftest import login_as

PETSTORE = "https://petstore3.swagger.io/api/v3"
COUNTRIES = "https://countries.trevorblades.com/graphql"
VALID_PET = {"id": 1, "name": "Fido", "photoUrls": []}


@pytest.fixture(autouse=True)
def _demo(monkeypatch):
    monkeypatch.setenv("PARITY_DEMO", "1")
    session = SessionLocal()
    try:
        ensure_demo_workspaces(session)
    finally:
        session.close()
    # Every outbound host resolves to one public address the mocks answer on.
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )


def _workspaces(client: TestClient) -> dict[str, dict]:
    return {w["name"]: client.get(f"/api/workspaces/{w['id']}").json() for w in client.get("/api/workspaces").json()}


def _send(client: TestClient, workspace: dict, method: str, url: str, body: str | None = None):
    return client.post(f"/api/workspaces/{workspace['id']}/requests", json={
        "method": method, "url": url, "headers": {}, "body": body,
    })


def test_an_anonymous_visitor_is_the_read_only_demo_user():
    me = TestClient(app).get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == {"id": DEMO_USER_ID, "username": "demo", "csrf_token": None, "demo": True}


def test_the_demo_lists_both_bundled_workspaces_with_graphql_starter_queries():
    workspaces = _workspaces(TestClient(app))
    assert set(workspaces) == {"Swagger Petstore", "Countries"}
    countries = workspaces["Countries"]
    country = next(n for n in countries["nodes"] if n["field_name"] == "country")
    assert country["example_query"].startswith('{ country(code: "") { ')
    assert all(n["example_query"] is None for n in workspaces["Swagger Petstore"]["nodes"])


def test_seeding_is_idempotent():
    session = SessionLocal()
    try:
        ensure_demo_workspaces(session)
        assert session.query(Workspace).filter(Workspace.user_id == DEMO_USER_ID).count() == 2
    finally:
        session.close()


def test_the_demo_user_cannot_create_workspaces_or_store_credentials():
    client = TestClient(app)
    petstore = _workspaces(client)["Swagger Petstore"]
    created = client.post("/api/workspaces", json={"name": "x", "schema_kind": "graphql", "raw_schema": "type Query { a: Int }"})
    assert created.status_code == 403
    credential = client.put(f"/api/workspaces/{petstore['id']}/credential", json={"header_name": "api_key", "value": "x"})
    assert credential.status_code == 403
    assert client.delete(f"/api/workspaces/{petstore['id']}/credential").status_code == 403


@respx.mock
def test_a_demo_request_is_checked_but_never_stored():
    client = TestClient(app)
    petstore = _workspaces(client)["Swagger Petstore"]
    respx.get("https://93.184.216.34/api/v3/pet/1").mock(return_value=httpx.Response(200, json={**VALID_PET, "id": "1"}))
    r = _send(client, petstore, "GET", f"{PETSTORE}/pet/1")
    assert r.status_code == 201
    result = r.json()
    assert result["drift_finding"]["status"] == "violated"
    assert result["request"]["node_id"] is not None
    assert result["request"]["id"] is None and result["drift_finding"]["id"] is None

    session = SessionLocal()
    try:
        assert session.query(Request).count() == 0
        assert session.get(Node, result["request"]["node_id"]).call_count == 0
    finally:
        session.close()
    assert client.get(f"/api/workspaces/{petstore['id']}/requests").json() == []


@respx.mock
def test_a_demo_graphql_starter_query_round_trips():
    client = TestClient(app)
    countries = _workspaces(client)["Countries"]
    continents = next(n for n in countries["nodes"] if n["field_name"] == "continents")
    respx.post("https://93.184.216.34/graphql").mock(
        return_value=httpx.Response(200, json={"data": {"continents": [{"code": "EU", "name": None}]}})
    )
    r = _send(client, countries, "POST", COUNTRIES, json.dumps({"query": continents["example_query"]}))
    assert r.status_code == 201
    assert r.json()["drift_finding"]["status"] == "violated"
    assert r.json()["drift_finding"]["detail"].startswith("data.continents[0].name: null")


@pytest.mark.parametrize(("method", "url", "reason"), [
    ("POST", f"{PETSTORE}/pet", "only sends GET"),
    ("DELETE", f"{PETSTORE}/pet/1", "only sends GET"),
    ("GET", "https://example.com/api/v3/pet/1", "only sends requests to https://petstore3.swagger.io"),
    ("GET", "http://petstore3.swagger.io/api/v3/pet/1", "only sends requests to"),
    ("GET", "https://petstore3.swagger.io:8443/api/v3/pet/1", "only sends requests to"),
    ("GET", "https://petstore3.swagger.io:99999/api/v3/pet/1", "only sends requests to"),
])
def test_the_demo_only_sends_safe_requests_to_the_declared_origin(method, url, reason):
    client = TestClient(app)
    r = _send(client, _workspaces(client)["Swagger Petstore"], method, url)
    assert r.status_code == 403
    assert reason in r.json()["detail"]


def test_the_graphql_demo_only_sends_post_to_its_endpoint():
    client = TestClient(app)
    countries = _workspaces(client)["Countries"]
    assert _send(client, countries, "GET", COUNTRIES).status_code == 403
    assert _send(client, countries, "POST", "https://countries.trevorblades.com.evil.example/graphql").status_code == 403


def test_a_signed_in_user_on_a_demo_instance_keeps_full_access():
    session = SessionLocal()
    try:
        user = User(github_id="demo-instance-user", username="someone")
        session.add(user)
        session.commit()
        user_id = user.id
    finally:
        session.close()
    client = TestClient(app)
    login_as(client, user_id)
    assert client.get("/api/auth/me").json()["demo"] is False
    assert client.get("/api/workspaces").json() == []
    created = client.post("/api/workspaces", json={"name": "x", "schema_kind": "graphql", "raw_schema": "type Query { a: Int }"})
    assert created.status_code == 201


def test_github_sign_in_is_404_when_not_configured(monkeypatch):
    monkeypatch.delenv("GITHUB_CLIENT_ID")
    r = TestClient(app).get("/api/auth/github/login", follow_redirects=False)
    assert r.status_code == 404


@pytest.fixture
def _live_limiter():
    limiter.enabled = True
    limiter.reset()
    yield
    limiter.reset()
    limiter.enabled = False


@respx.mock
def test_each_demo_visitor_is_limited_by_address(_live_limiter):
    client = TestClient(app, client=("198.51.100.1", 1000))
    petstore = _workspaces(client)["Swagger Petstore"]
    respx.get("https://93.184.216.34/api/v3/pet/1").mock(return_value=httpx.Response(200, json=VALID_PET))
    statuses = [_send(client, petstore, "GET", f"{PETSTORE}/pet/1").status_code for _ in range(21)]
    assert statuses == [201] * 20 + [429]
    # Another address still has its own allowance.
    other = TestClient(app, client=("198.51.100.2", 1000))
    assert _send(other, petstore, "GET", f"{PETSTORE}/pet/1").status_code == 201


@respx.mock
def test_all_demo_visitors_share_one_ceiling(_live_limiter):
    clients = [TestClient(app, client=(f"198.51.100.{i}", 1000)) for i in range(1, 5)]
    petstore = _workspaces(clients[0])["Swagger Petstore"]
    respx.get("https://93.184.216.34/api/v3/pet/1").mock(return_value=httpx.Response(200, json=VALID_PET))
    statuses = [_send(c, petstore, "GET", f"{PETSTORE}/pet/1").status_code for c in clients for _ in range(16)]
    # 64 requests, at most 16 per address: only the shared 60/minute ceiling applies.
    assert statuses.count(201) == 60
    assert statuses[60:] == [429] * 4


@respx.mock
def test_a_demo_send_does_not_follow_a_redirect_off_the_declared_origin():
    client = TestClient(app)
    petstore = _workspaces(client)["Swagger Petstore"]
    respx.get("https://93.184.216.34/api/v3/pet/1").mock(
        return_value=httpx.Response(302, headers={"location": "https://elsewhere.example/steal"})
    )
    elsewhere = respx.get("https://93.184.216.34/steal").mock(return_value=httpx.Response(200, text="secret"))
    r = _send(client, petstore, "GET", f"{PETSTORE}/pet/1")
    assert r.status_code == 201
    assert r.json()["response"]["status_code"] == 302
    assert not elsewhere.called


@respx.mock
def test_requests_turned_away_per_address_do_not_use_up_the_shared_ceiling(_live_limiter):
    noisy = TestClient(app, client=("198.51.100.9", 1000))
    petstore = _workspaces(noisy)["Swagger Petstore"]
    respx.get("https://93.184.216.34/api/v3/pet/1").mock(return_value=httpx.Response(200, json=VALID_PET))
    noisy_statuses = [_send(noisy, petstore, "GET", f"{PETSTORE}/pet/1").status_code for _ in range(30)]
    assert noisy_statuses.count(201) == 20
    # 20 of the 60 shared slots are used; the 10 rejected requests took none.
    others = [TestClient(app, client=(f"198.51.100.{i}", 1000)) for i in (1, 2)]
    statuses = [_send(c, petstore, "GET", f"{PETSTORE}/pet/1").status_code for c in others for _ in range(20)]
    assert statuses == [201] * 40
