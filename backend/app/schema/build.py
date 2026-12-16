"""Turns a parsed schema document into a Workspace with its nodes."""

from __future__ import annotations

from typing import Any

from app.models import Node, Workspace
from app.schema.graphql import parse_graphql
from app.schema.openapi import extract_base_path, parse_openapi


def build_workspace(user_id: str, name: str, schema_kind: str, schema_source: str, spec: dict[str, Any] | str) -> Workspace:
    """Returns an unsaved Workspace holding one Node per operation or root
    field. Raises OpenAPIValidationError or GraphQLValidationError when
    `spec` is not a valid document of `schema_kind`."""
    if schema_kind == "openapi":
        parsed, base_path = parse_openapi(spec), extract_base_path(spec)
    else:
        parsed, base_path = parse_graphql(spec), ""
    return Workspace(
        user_id=user_id, name=name, schema_kind=schema_kind, schema_source=schema_source,
        raw_schema=spec, base_path=base_path, nodes=[Node(**fields) for fields in parsed],
    )
