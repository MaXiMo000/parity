"""The public read-only demo, on when PARITY_DEMO=1.

Visitors without a session act as one shared demo user who owns two
bundled workspaces (Swagger Petstore over OpenAPI, Countries over GraphQL).
The demo user cannot create workspaces or store credentials, may only send
GET (REST) or POST (GraphQL) requests to the workspace's own declared
origin, and its requests are checked but never stored."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.models import User, Workspace
from app.schema.build import build_workspace

DEMO_USER_ID = "00000000-0000-0000-0000-0000000000de"
# All anonymous demo traffic together, on top of the per-client limit: a
# spoofed X-Forwarded-For can dodge a per-client key, not this one.
DEMO_POOL_LIMIT = "60/minute"

_SPECS = Path(__file__).parent / "demo_specs"
# (name, kind, declared source URL, bundled schema file)
_WORKSPACES = (
    ("Swagger Petstore", "openapi", "https://petstore3.swagger.io/api/v3/openapi.json", "petstore-openapi.json"),
    ("Countries", "graphql", "https://countries.trevorblades.com/graphql", "countries-graphql-introspection.json"),
)


def demo_enabled() -> bool:
    return os.environ.get("PARITY_DEMO") == "1"


def is_demo_user(user: User) -> bool:
    return user.id == DEMO_USER_ID


def outside_demo_pool(request: Request) -> bool:
    """Exempts signed-in users (and every request when the demo is off)
    from the shared demo limit."""
    return not demo_enabled() or bool(request.session.get("user_id"))


def require_writable(user: User) -> None:
    if is_demo_user(user):
        raise HTTPException(status_code=403, detail="the public demo is read-only")


def ensure_demo_workspaces(session: Session) -> None:
    """Creates the demo user and any missing demo workspace. Idempotent."""
    if session.get(User, DEMO_USER_ID) is None:
        session.add(User(id=DEMO_USER_ID, github_id=None, username="demo"))
        session.flush()
    existing = {name for (name,) in session.query(Workspace.name).filter(Workspace.user_id == DEMO_USER_ID)}
    for name, kind, source, filename in _WORKSPACES:
        if name not in existing:
            spec = json.loads((_SPECS / filename).read_text())
            session.add(build_workspace(DEMO_USER_ID, name, kind, source, spec["data"] if kind == "graphql" else spec))
    session.commit()


def demo_send_refusal(workspace: Workspace, method: str, url: str) -> str | None:
    """Why the demo user may not send this request, or None if it may."""
    allowed = "POST" if workspace.schema_kind == "graphql" else "GET"
    if method.upper() != allowed:
        return f"the public demo only sends {allowed} requests to this API"
    declared = urlsplit(workspace.schema_source)
    try:
        target = urlsplit(url)
        same_origin = (target.scheme, target.hostname, target.port) == (declared.scheme, declared.hostname, declared.port)
    except ValueError:  # e.g. a port outside 0-65535
        same_origin = False
    if not same_origin:
        return f"the public demo only sends requests to {declared.scheme}://{declared.netloc}"
    return None
