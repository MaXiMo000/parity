"""Checks a REST response against the operation's declared contract: the
status code must be declared (exactly, by range, or by "default"), and the
body is validated with jsonschema against the JSON schema declared for
that status."""

from __future__ import annotations

import json
from typing import Any

import jsonschema

from app.schema.openapi import declared_response, is_json_media_type, json_body_schema, media_type


def check_rest_drift(
    spec: dict[str, Any], path_template: str, method: str, status_code: int,
    content_type: str | None, response_body_text: str | None,
) -> tuple[str, str | None]:
    """Returns (status, detail): "matched", "violated", or
    "unverified_no_schema" when the declared response promises a body this
    check cannot validate (a non-JSON body, or no usable JSON schema). The
    caller handles "unverified_no_match", when no node matched at all.
    A response without a Content-Type is treated as JSON."""
    declared_key, response_obj = declared_response(spec, path_template, method, status_code)
    if declared_key is None:
        return "violated", f"status {status_code} is not a declared response of {method.upper()} {path_template}"
    content = response_obj.get("content")
    if not content:
        return "matched", f"status {status_code} is declared ({declared_key}) with no response body"
    media = media_type(content_type or "")
    declared_types = {media_type(k) for k in content}
    if media and not declared_types & {media, media.split("/")[0] + "/*", "*/*"}:
        return "violated", f"Content-Type {media} is not declared for {declared_key} (declared: {', '.join(sorted(declared_types))})"
    if media and not is_json_media_type(media):
        return "unverified_no_schema", f"a {media} body is declared for {declared_key}; only JSON bodies are checked"
    schema = json_body_schema(response_obj, spec, media or "application/json")
    if schema is None:
        return "unverified_no_schema", f"status {status_code} is declared ({declared_key}) without a JSON body schema"
    try:
        body: Any = json.loads(response_body_text) if response_body_text else None
    except ValueError:
        return "violated", "response body is not valid JSON"
    try:
        jsonschema.validate(body, schema)
    except jsonschema.ValidationError as exc:
        return "violated", f"{exc.json_path}: {exc.message} (status {status_code}, declared as {declared_key})"
    except Exception as exc:  # noqa: BLE001 -- a malformed or unresolvable declared
        # schema (a dangling $ref left by openapi.py's cycle guard, or a
        # jsonschema.SchemaError) leaves nothing to check against.
        return "unverified_no_schema", f"declared schema could not be used: {exc}"
    return "matched", None
