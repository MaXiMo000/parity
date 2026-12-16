"""Shared in-memory rate limiter. In-memory fits the single-instance deploy
in render.yaml; a multi-instance deploy would need a shared store.

Keyed by the signed-in user id when a session exists, else by client
address, so users behind one shared IP don't throttle each other."""

from __future__ import annotations

from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request


def rate_limit_key(request: Request) -> str:
    user_id = request.session.get("user_id") if hasattr(request, "session") else None
    # Prefixed so a client-supplied X-Forwarded-For can't name a user's bucket.
    return f"user:{user_id}" if user_id else f"ip:{get_remote_address(request)}"


limiter = Limiter(key_func=rate_limit_key)
