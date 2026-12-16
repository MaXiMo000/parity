"""Checks a GraphQL response against the workspace's schema by walking the
request's own selection set for the matched root field. Every selected
field, at any depth, must be present (unless @skip/@include makes it
optional) and null only where the schema allows it; lists, built-in
scalars, enum values and object shapes are checked too. Fragments and
aliases are followed; for an interface or union, `__typename` picks the
concrete type.

GraphQL errors are part of the protocol: a partial response whose nulls
sit only where the schema allows them still matches, with the errors in
the detail."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from graphql import (
    FieldNode,
    FragmentDefinitionNode,
    GraphQLNamedType,
    GraphQLSchema,
    InlineFragmentNode,
    SelectionNode,
    is_abstract_type,
    is_enum_type,
    is_list_type,
    is_non_null_type,
    is_object_type,
    is_scalar_type,
    validate,
)

from app.matching import parse_graphql_request
from app.schema.graphql import GraphQLValidationError, build_graphql_schema

_INT32 = range(-(2**31), 2**31)
# Custom scalars are not listed: any non-null JSON value is accepted.
_SCALAR_CHECKS = {
    "Int": lambda v: isinstance(v, int) and not isinstance(v, bool) and v in _INT32,
    "Float": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "String": lambda v: isinstance(v, str),
    "ID": lambda v: isinstance(v, (str, int)) and not isinstance(v, bool),
    "Boolean": lambda v: isinstance(v, bool),
}


def _applies(condition: GraphQLNamedType, declared: GraphQLNamedType, concrete: GraphQLNamedType | None, schema: GraphQLSchema) -> bool:
    if concrete is None:
        return condition.name == declared.name
    return condition.name == concrete.name or (is_abstract_type(condition) and schema.is_sub_type(condition, concrete))


def _collect_fields(
    selections: Sequence[SelectionNode], declared: GraphQLNamedType, concrete: GraphQLNamedType | None,
    schema: GraphQLSchema, fragments: dict[str, FragmentDefinitionNode],
    fields: dict[str, list], visited: set[tuple[str, bool]], optional: bool = False,
) -> None:
    """Groups one object value's selected fields by response key, as
    GraphQL's CollectFields does: `fields` maps key -> [field nodes,
    may_be_absent]. Each named fragment is expanded once (repeated spreads
    would otherwise multiply the work exponentially), and a key may be
    absent only if every occurrence sits under @skip or @include. Without
    a known concrete type, fragments on a concrete type are skipped."""
    for selection in selections:
        may_be_absent = optional or any(d.name.value in ("skip", "include") for d in selection.directives or ())
        if isinstance(selection, FieldNode):
            entry = fields.setdefault(selection.alias.value if selection.alias else selection.name.value, [[], True])
            entry[0].append(selection)
            entry[1] = entry[1] and may_be_absent
            continue
        if isinstance(selection, InlineFragmentNode):
            fragment = selection
        elif (selection.name.value, may_be_absent) in visited:
            continue
        else:
            visited.add((selection.name.value, may_be_absent))
            fragment = fragments.get(selection.name.value)
            if fragment is None:
                continue
        condition = fragment.type_condition
        if condition is None or _applies(schema.get_type(condition.name.value), declared, concrete, schema):
            _collect_fields(fragment.selection_set.selections, declared, concrete, schema, fragments, fields, visited, may_be_absent)


def _check_value(
    value: Any, type_: Any, selections: Sequence[SelectionNode], path: str,
    schema: GraphQLSchema, fragments: dict[str, FragmentDefinitionNode],
) -> str | None:
    """Returns the first contract violation in `value`, or None."""
    if is_non_null_type(type_):
        if value is None:
            return f"{path}: null, but the schema declares {type_} (non-null)"
        type_ = type_.of_type
    elif value is None:
        return None
    if is_list_type(type_):
        if not isinstance(value, list):
            return f"{path}: expected a list ({type_}), got {type(value).__name__}"
        for i, item in enumerate(value):
            detail = _check_value(item, type_.of_type, selections, f"{path}[{i}]", schema, fragments)
            if detail:
                return detail
        return None
    if is_enum_type(type_):
        return None if isinstance(value, str) and value in type_.values else f"{path}: {value!r} is not a value of enum {type_.name}"
    if is_scalar_type(type_):
        check = _SCALAR_CHECKS.get(type_.name)
        return None if check is None or check(value) else f"{path}: expected {type_.name}, got {type(value).__name__}"
    if not isinstance(value, dict):
        return f"{path}: expected an object ({type_.name}), got {type(value).__name__}"

    concrete = None if is_abstract_type(type_) else type_
    typename = value.get("__typename")
    if concrete is None and isinstance(typename, str):
        concrete = schema.get_type(typename)
        if not (is_object_type(concrete) and schema.is_sub_type(type_, concrete)):
            return f"{path}.__typename: {typename!r} is not a possible type of {type_.name}"
    owner = concrete or type_
    fields: dict[str, list] = {}
    _collect_fields(selections, type_, concrete, schema, fragments, fields, set())
    for key, (nodes, may_be_absent) in fields.items():
        if key not in value:
            if may_be_absent:
                continue
            return f"{path}.{key}: selected but missing from the response"
        name = nodes[0].name.value  # validation guarantees one field name per response key
        if name == "__typename":
            if is_object_type(owner) and value[key] != owner.name:
                return f"{path}.{key}: expected {owner.name!r}, got {value[key]!r}"
            continue
        sub_selections = [s for node in nodes if node.selection_set for s in node.selection_set.selections]
        detail = _check_value(value[key], owner.fields[name].type, sub_selections, f"{path}.{key}", schema, fragments)
        if detail:
            return detail
    return None


def check_graphql_drift(
    schema_input: dict[str, Any] | str, request_body_text: str | None, response_body_text: str | None,
) -> tuple[str, str | None]:
    """Returns (status, detail): "matched", "violated", or
    "unverified_no_schema" when there is nothing checkable (no data, or a
    query that doesn't validate against the declared schema).
    `schema_input` is the workspace's raw schema (introspection data or
    SDL)."""
    try:
        payload = json.loads(response_body_text) if response_body_text else None
    except ValueError:
        return "violated", "response body is not valid JSON"
    if not isinstance(payload, dict):
        return "violated", "response body is not a JSON object"
    data, errors = payload.get("data"), payload.get("errors")
    if errors and not isinstance(data, dict):
        # Rejected before execution, or a non-null root field failed.
        return "unverified_no_schema", f"no data to check; the response carried GraphQL errors: {errors}"
    if not isinstance(data, dict):
        return "violated", "response has no 'data' object to check"

    parsed = parse_graphql_request(request_body_text)
    if parsed is None:
        return "unverified_no_schema", "the request body is not a GraphQL query"
    document, operation = parsed
    try:
        schema = build_graphql_schema(schema_input)
    except GraphQLValidationError as exc:
        return "unverified_no_schema", str(exc)
    problems = validate(schema, document)
    if problems:
        return "unverified_no_schema", f"the query does not validate against the declared schema: {problems[0].message}"

    fragments = {d.name.value: d for d in document.definitions if isinstance(d, FragmentDefinitionNode)}
    root = schema.get_root_type(operation.operation)
    # Only the first root field: the one the request was matched to.
    detail = _check_value(data, root, operation.selection_set.selections[:1], "data", schema, fragments)
    if detail:
        return "violated", detail
    if errors:
        return "matched", f"the data matches the schema; the response also carried GraphQL errors: {errors}"
    return "matched", None
