"""GraphQL ingestion: live introspection over HTTP, or a pasted SDL
document, both producing one node per Query/Mutation field. Subscriptions
use a streaming transport and are out of scope."""

from __future__ import annotations

from typing import Any

from graphql import (
    GraphQLList,
    GraphQLNonNull,
    GraphQLSchema,
    build_client_schema,
    build_schema,
    get_introspection_query,
    get_named_type,
    get_nullable_type,
    is_enum_type,
    is_input_object_type,
    is_leaf_type,
    is_list_type,
    is_required_argument,
    is_union_type,
)

from app.proxy.ssrf_guard import send_pinned

_ROOT_TYPES = ("Query", "Mutation")


class GraphQLFetchError(Exception):
    pass


class GraphQLValidationError(Exception):
    pass


def fetch_introspection(source: str) -> dict[str, Any]:
    """`source` is a GraphQL endpoint URL. POSTs the standard
    introspection query and returns its `data` payload -- the same shape
    `parse_graphql` accepts directly. Sent through the SSRF guard."""
    resp = send_pinned("POST", source, GraphQLFetchError, json={"query": get_introspection_query()})
    if resp.status_code != 200:
        raise GraphQLFetchError(f"{source} returned HTTP {resp.status_code}")
    try:
        payload = resp.json()
    except ValueError as exc:
        raise GraphQLFetchError(f"{source} did not return valid JSON") from exc
    if not isinstance(payload, dict):
        raise GraphQLFetchError(f"{source} did not return a JSON object")
    if payload.get("errors"):
        raise GraphQLFetchError(f"{source} returned GraphQL errors: {payload['errors']}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise GraphQLFetchError(f"{source} returned no introspection data")
    return data


def _describe_type(t: Any) -> dict[str, Any]:
    """Flattens a graphql-core type object into a small JSON-safe shape:
    {"kind": "NAMED", "name": "...", "nullable": bool} or, for a list,
    {"kind": "LIST", "of": <nested>, "nullable": bool}. NonNull unwraps to
    its inner type with nullable=False (GraphQLNonNull never wraps another
    GraphQLNonNull, so one unwrap per level is exact)."""
    if isinstance(t, GraphQLNonNull):
        inner = _describe_type(t.of_type)
        inner["nullable"] = False
        return inner
    if isinstance(t, GraphQLList):
        return {"kind": "LIST", "of": _describe_type(t.of_type), "nullable": True}
    return {"kind": "NAMED", "name": t.name, "nullable": True}


def build_graphql_schema(schema_input: dict[str, Any] | str) -> GraphQLSchema:
    """`schema_input` is either a pasted SDL document (str) or an
    introspection result's `data` payload (dict, e.g. fetch_introspection's
    return value). Raises GraphQLValidationError if it doesn't build into a
    schema."""
    try:
        return build_schema(schema_input) if isinstance(schema_input, str) else build_client_schema(schema_input)
    except Exception as exc:  # noqa: BLE001 -- build_schema raises GraphQLSyntaxError,
        # build_client_schema raises TypeError or KeyError on a malformed
        # payload; they share no base class but Exception.
        raise GraphQLValidationError(f"not a valid GraphQL schema: {exc}") from exc


def _placeholder(type_: Any) -> str:
    named = get_named_type(type_)
    if is_list_type(get_nullable_type(type_)):
        return "[]"
    if is_enum_type(named):
        return next(iter(named.values))
    if is_input_object_type(named):
        return "{}"
    return {"Int": "0", "Float": "0", "Boolean": "false"}.get(named.name, '""')


def example_query(schema: GraphQLSchema, root_type_name: str, field_name: str) -> str:
    """A starter document for one root field: its required arguments with
    placeholder values, selecting every argument-free leaf field of the
    type it returns (`__typename` for a union or a type with none)."""
    root = schema.query_type if root_type_name == "Query" else schema.mutation_type
    field = root.fields[field_name]
    args = ", ".join(f"{name}: {_placeholder(arg.type)}" for name, arg in field.args.items() if is_required_argument(arg))
    call = f"{field_name}({args})" if args else field_name
    returned = get_named_type(field.type)
    if not is_leaf_type(returned):
        leaves = [] if is_union_type(returned) else [
            name for name, sub in returned.fields.items()
            if is_leaf_type(get_named_type(sub.type)) and not any(map(is_required_argument, sub.args.values()))
        ]
        call = f"{call} {{ {' '.join(leaves or ['__typename'])} }}"
    return f"{'mutation ' if root_type_name == 'Mutation' else ''}{{ {call} }}"


def parse_graphql(schema_input: dict[str, Any] | str) -> list[dict[str, Any]]:
    """Returns a flat list of node dicts, one per field of Query or
    Mutation (see build_graphql_schema for `schema_input`)."""
    schema = build_graphql_schema(schema_input)
    nodes: list[dict[str, Any]] = []
    for type_name in _ROOT_TYPES:
        root_type = getattr(schema, f"{type_name.lower()}_type", None)
        if root_type is None:
            continue
        for field_name, field in root_type.fields.items():
            args_schema = (
                {arg_name: _describe_type(arg.type) for arg_name, arg in field.args.items()}
                if field.args
                else None
            )
            nodes.append({
                "kind": "graphql_field",
                "method": None,
                "path_template": None,
                "operation_id": None,
                "type_name": type_name,
                "field_name": field_name,
                "declared_request_schema": args_schema,
                "declared_response_schema": _describe_type(field.type),
            })
    return nodes
