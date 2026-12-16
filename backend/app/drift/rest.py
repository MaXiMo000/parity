"""Checks a REST response against the operation's declared contract: the
status code must be declared (exactly, by range, or by "default"), and the
body is validated with jsonschema against the JSON schema declared for
that status."""

from __future__ import annotations

import json
from typing import Any

import jsonschema

from app.schema.openapi import declared_response, json_body_schema


def check_rest_drift(
    spec: dict[str, Any], path_template: str, method: str, status_code: int, response_body_text: str | None,
) -> tuple[str, str | None]:
    """Returns (status, detail): "matched", "violated", or
    "unverified_no_schema" when the declared response promises a body this
    check cannot validate (no JSON schema, or an unusable one). The caller
    handles "unverified_no_match", when no node matched at all."""
    declared_key, response_obj = declared_response(spec, path_template, method, status_code)
    if declared_key is None:
        return "violated", f"status {status_code} is not a declared response of {method.upper()} {path_template}"
    if not response_obj.get("content"):
        return "matched", f"status {status_code} is declared ({declared_key}) with no response body"
    schema = json_body_schema(response_obj, spec)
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
