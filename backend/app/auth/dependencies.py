"""Per-user access control. get_current_user reads the session set by
GitHub sign-in (or, in demo mode, falls back to the read-only demo user);
get_owned_workspace is the one ownership check every workspace-scoped
route uses (a 404, not 403, on a mismatch, so another user's workspace id
cannot be confirmed to exist); require_csrf guards every mutating route."""

from __future__ import annotations

import secrets
import uuid

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import get_session
from app.demo import DEMO_USER_ID, demo_enabled
from app.models import User, Workspace


def get_current_user(request: Request, session: Session = Depends(get_session)) -> User:
    user_id = request.session.get("user_id") or (DEMO_USER_ID if demo_enabled() else None)
    if not user_id:
        raise HTTPException(status_code=401, detail="not authenticated")
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="not authenticated")
    return user


def require_csrf(request: Request) -> None:
    """Double-submit CSRF check. The production session cookie is
    SameSite=None (split-origin deploy), which drops the browser's built-in
    CSRF protection, and CORS only stops a cross-site page from reading a
    response, not from firing a request with the cookie attached. A
    cross-site form cannot set a custom header, so the header must match
    the token stored in the session. Compared in constant time.

    A demo visitor has no session to ride on, and the demo user can change
    nothing, so there is nothing to forge."""
    if demo_enabled() and not request.session.get("user_id"):
        return
    session_token = request.session.get("csrf_token")
    header_token = request.headers.get("x-csrf-token")
    if not session_token or not header_token or not secrets.compare_digest(header_token, session_token):
        raise HTTPException(status_code=403, detail="missing or invalid CSRF token")


def get_owned_workspace(workspace_id: str, current_user: User, session: Session) -> Workspace:
    try:
        uuid.UUID(workspace_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="unknown workspace id")
    workspace = session.get(Workspace, workspace_id)
    if workspace is None or workspace.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="unknown workspace id")
    return workspace
