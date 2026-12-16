"""GitHub sign-in routes: the authorization-code flow, a signed-cookie
session (SessionMiddleware, registered in app/main.py), and an upsert of
the signed-in GitHub user."""

from __future__ import annotations

import os
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, require_csrf
from app.auth.github import GitHubOAuthError, build_authorize_url, exchange_code_for_token, fetch_github_user, new_state
from app.db import get_session
from app.demo import is_demo_user
from app.models import User
from app.ratelimit import limiter

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/github/login")
# Keyed by client address: no session exists yet at this point.
@limiter.limit("10/minute")
def github_login(request: Request):
    if not os.environ.get("GITHUB_CLIENT_ID"):  # optional in demo mode
        raise HTTPException(status_code=404, detail="GitHub sign-in is not configured")
    state = new_state()
    # A short list, so sign-in started in two tabs works in both; capped so
    # abandoned attempts can't grow the session cookie.
    states = request.session.setdefault("oauth_states", [])
    states.append(state)
    del states[:-5]
    request.session["oauth_states"] = states
    redirect_uri = os.environ["GITHUB_CALLBACK_URL"]
    return RedirectResponse(build_authorize_url(redirect_uri, state))


@router.get("/github/callback")
@limiter.limit("10/minute")
def github_callback(request: Request, code: str, state: str, session: Session = Depends(get_session)):
    states = request.session.get("oauth_states", [])
    if state not in states:
        raise HTTPException(status_code=400, detail="invalid OAuth state")
    states.remove(state)
    request.session["oauth_states"] = states

    redirect_uri = os.environ["GITHUB_CALLBACK_URL"]
    try:
        token = exchange_code_for_token(code, redirect_uri)
        profile = fetch_github_user(token)
    except GitHubOAuthError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if not profile.get("id"):
        raise HTTPException(status_code=502, detail="GitHub profile response is missing an id")
    github_id = str(profile["id"])
    username = profile.get("login") or github_id
    user = session.query(User).filter(User.github_id == github_id).one_or_none()
    if user is None:
        user = User(github_id=github_id, username=username)
        session.add(user)
    else:
        user.username = username
    session.commit()

    request.session["user_id"] = user.id
    # A fresh CSRF token per sign-in; logout clears the session and the token.
    request.session["csrf_token"] = secrets.token_urlsafe(32)
    frontend_origin = os.environ.get("FRONTEND_ORIGIN", "http://localhost:5173")
    return RedirectResponse(frontend_origin)


@router.get("/me")
def auth_me(request: Request, current_user: User = Depends(get_current_user)) -> dict:
    return {
        "id": current_user.id, "username": current_user.username,
        "csrf_token": request.session.get("csrf_token"), "demo": is_demo_user(current_user),
    }


@router.post("/logout", dependencies=[Depends(require_csrf)])
def logout(request: Request) -> dict:
    request.session.clear()
    return {"status": "ok"}
