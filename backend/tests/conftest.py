"""Tests run against a disposable local Postgres, not sqlite or a mock."""

from __future__ import annotations

import base64
import json
import os
import secrets

import httpx
import itsdangerous
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import DEFAULT_USER_ID, SessionLocal, engine, ensure_default_user
from app.models import Base
from app.ratelimit import limiter

TEST_SESSION_SECRET = "test-only-session-secret"
os.environ.setdefault("SESSION_SECRET_KEY", TEST_SESSION_SECRET)
os.environ.setdefault("GITHUB_CLIENT_ID", "test-client-id")
os.environ.setdefault("GITHUB_CLIENT_SECRET", "test-client-secret")
os.environ.setdefault("GITHUB_CALLBACK_URL", "http://testserver/api/auth/github/callback")
os.environ.setdefault("FERNET_KEY", "L3RY_MnUUvW0V0jjkBaLpN7RB1P_yBc-K4jSAG6ZmA0=")

# Each test file shares one TestClient (one user id, one fake IP), so a live
# limiter would trip across unrelated tests. test_rate_limit.py re-enables it.
limiter.enabled = False


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.create_all(engine)
    session = SessionLocal()
    try:
        ensure_default_user(session)
    finally:
        session.close()
    yield
    with engine.begin() as conn:
        conn.execute(text('TRUNCATE workspace, node, "user" RESTART IDENTITY CASCADE'))
    # Outside the `with` block: the TRUNCATE holds an ACCESS EXCLUSIVE lock
    # until it commits, so a SELECT on "user" inside the block would deadlock.
    ensure_default_user(SessionLocal())


def login_as(client: TestClient, user_id: str) -> str:
    """Signs a session cookie with the app's SESSION_SECRET_KEY, so a test
    can authenticate a TestClient without a GitHub round-trip (the OAuth
    routes themselves are tested with respx mocking GitHub).

    Also embeds a csrf_token in the session, as github_callback does, and
    sets it as the client's default X-CSRF-Token header, so mutating calls
    pass the CSRF check like a signed-in browser. Returns the token for
    tests that need to send a wrong one."""
    csrf_token = secrets.token_urlsafe(32)
    signer = itsdangerous.TimestampSigner(os.environ["SESSION_SECRET_KEY"])
    payload = base64.b64encode(json.dumps({"user_id": user_id, "csrf_token": csrf_token}).encode("utf-8"))
    signed = signer.sign(payload).decode("utf-8")
    # client.cookies.set() stamps domain="", so a later Set-Cookie (e.g.
    # logout's deletion cookie) would never replace it. Going through
    # extract_cookies gives the cookie the same domain a real response would.
    fake_response = httpx.Response(
        200,
        headers={"set-cookie": f"session={signed}; path=/"},
        request=httpx.Request("GET", str(client.base_url)),
    )
    client.cookies.extract_cookies(fake_response)
    client.headers["X-CSRF-Token"] = csrf_token
    return csrf_token
