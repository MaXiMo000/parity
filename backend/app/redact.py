"""Redacts sensitive header values before a Request/Response is persisted.
The live request still carries the real value; only the stored copy is
scrubbed."""

from __future__ import annotations

from app.proxy.ssrf_guard import SENSITIVE_HEADERS


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    return {
        key: ("[REDACTED]" if key.lower() in SENSITIVE_HEADERS else value)
        for key, value in headers.items()
    }
