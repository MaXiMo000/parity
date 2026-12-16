import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.middleware.sessions import SessionMiddleware

from app.body_limit import MaxBodySizeMiddleware
from app.db import SessionLocal, ensure_default_user
from app.demo import demo_enabled, ensure_demo_workspaces
from app.ratelimit import limiter
from app.routes.auth import router as auth_router
from app.routes.workspaces import router as workspaces_router
from app.routes.requests import router as requests_router
from app.routes.curl_parse import router as curl_parse_router

# "development" (default) suits plain-HTTP local dev behind Vite's proxy.
# "production" makes the session cookie SameSite=None + Secure (needed when
# the frontend and backend live on different origins) and requires
# SESSION_SECRET_KEY, so a misconfigured deploy fails at boot rather than
# on its first request.
PARITY_ENV = os.environ.get("PARITY_ENV", "development")
_IS_PRODUCTION = PARITY_ENV == "production"

if _IS_PRODUCTION and os.environ.get("SESSION_SECRET_KEY") is None:
    raise RuntimeError("SESSION_SECRET_KEY is required when PARITY_ENV=production (see docs/deploy.md)")
# GitHub sign-in (and the credential store behind it) is required, except
# in demo mode, where it is optional but all-or-nothing.
_SIGN_IN_VARS = ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "GITHUB_CALLBACK_URL", "FERNET_KEY")
if not demo_enabled() or any(os.environ.get(v) for v in _SIGN_IN_VARS):
    for _required_var in _SIGN_IN_VARS:
        if not os.environ.get(_required_var):
            raise RuntimeError(f"{_required_var} is required (see docs/github-oauth.md) -- refusing to boot without it")

# Validate FERNET_KEY at boot too, so a malformed key fails here instead of
# on the first encrypt/decrypt call.
if os.environ.get("FERNET_KEY"):
    from cryptography.fernet import Fernet
    try:
        Fernet(os.environ["FERNET_KEY"].encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise RuntimeError(f"FERNET_KEY is not a valid Fernet key (see docs/github-oauth.md): {exc}") from exc


@asynccontextmanager
async def lifespan(app: FastAPI):
    session = SessionLocal()
    try:
        ensure_default_user(session)
        if demo_enabled():
            ensure_demo_workspaces(session)
    finally:
        session.close()
    yield


app = FastAPI(title="parity", version="0.1.0", lifespan=lifespan)

# Per-route limits live on the routes themselves (@limiter.limit).
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get("SESSION_SECRET_KEY", "dev-only-insecure-secret-change-before-any-real-deploy"),
    # A cross-site cookie needs SameSite=None, which browsers only accept
    # with Secure; plain-HTTP local dev needs Lax without Secure.
    same_site="none" if _IS_PRODUCTION else "lax",
    https_only=_IS_PRODUCTION,
)
app.add_middleware(
    CORSMiddleware,
    # Credentialed CORS (the session cookie) cannot use "*"; it needs the
    # one exact frontend origin.
    allow_origins=[os.environ.get("FRONTEND_ORIGIN", "http://localhost:5173")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Added last so it runs outermost: an oversized request is rejected before
# CORS or session handling.
app.add_middleware(MaxBodySizeMiddleware)

app.include_router(auth_router)
app.include_router(workspaces_router)
app.include_router(requests_router)
app.include_router(curl_parse_router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
