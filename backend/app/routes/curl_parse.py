"""POST /api/curl-parse: parses a curl command, no side effects."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.auth.dependencies import get_current_user
from app.models import User
from app.proxy.curl_parser import CurlParseError, parse_curl
from app.ratelimit import limiter
from app.schemas import CurlParseRequest

router = APIRouter(prefix="/api", tags=["curl"])


@router.post("/curl-parse")
@limiter.limit("30/minute")  # CPU-only, but reachable without signing in on a demo instance
def curl_parse_route(request: Request, payload: CurlParseRequest, current_user: User = Depends(get_current_user)) -> dict:
    try:
        return parse_curl(payload.curl)
    except CurlParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
