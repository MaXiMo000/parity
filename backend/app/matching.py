"""Matches a sent request to its node. REST: method + path template, with
literal segments beating a template at the same position (so
/pet/findByStatus is not claimed by /pet/{petId}). GraphQL: the first
operation's first top-level field."""

from __future__ import annotations

import json
from urllib.parse import urlparse

from graphql import FieldNode, GraphQLSyntaxError, OperationDefinitionNode, parse


def same_declared_host(request_url: str, workspace_schema_source: str) -> bool:
    """Whether a request went to the workspace's declared API host, so a
    request to an unrelated host is never credited to a node by path or
    body shape alone.

    `workspace_schema_source` is the URL the schema came from (the API host
    for REST, the endpoint itself for GraphQL, as the frontend's guessUrl
    assumes), or "pasted". Compares hostnames case-insensitively, not full
    origins. A pasted schema has no host to compare, so this returns True.
    This is a correctness check, not a security boundary (the SSRF guard
    is)."""
    declared_host = urlparse(workspace_schema_source).hostname
    if not declared_host:
        return True
    request_host = urlparse(request_url).hostname
    if not request_host:
        return False
    return request_host.lower() == declared_host.lower()


def match_rest_node(nodes: list[dict], method: str, url: str, base_path: str) -> dict | None:
    """`nodes` are REST node dicts carrying at least `id`, `method`,
    `path_template`. `base_path` (Workspace.base_path) is stripped from
    the request's path before matching -- a real spec's declared paths
    are relative to its servers[0].url, not to the request's full path.
    Returns the best-matching node dict, or None if no node's template
    has the same segment count and (literal-or-template) shape as the
    request path."""
    path = urlparse(url).path
    if base_path and path.startswith(base_path):
        path = path[len(base_path):]
    path_segs = [s for s in path.strip("/").split("/") if s]

    best: dict | None = None
    best_score = -1
    for node in nodes:
        if node.get("method") is None or node["method"].upper() != method.upper():
            continue
        tmpl = node.get("path_template")
        if tmpl is None:
            continue
        tmpl_segs = [s for s in tmpl.strip("/").split("/") if s]
        if len(tmpl_segs) != len(path_segs):
            continue
        score = 0
        ok = True
        for tmpl_seg, path_seg in zip(tmpl_segs, path_segs):
            if tmpl_seg.startswith("{") and tmpl_seg.endswith("}"):
                continue
            if tmpl_seg == path_seg:
                score += 1
            else:
                ok = False
                break
        if ok and score > best_score:
            best = node
            best_score = score
    return best


def match_graphql_node(nodes: list[dict], request_body_text: str | None) -> dict | None:
    """Parses a GraphQL-over-HTTP body ({"query": "...", "variables": {...}})
    and matches its operation type + first top-level field to a node.
    `nodes` are dicts carrying at least `id`, `type_name`, `field_name`.
    Returns None if the body isn't JSON with a string "query", the query
    doesn't parse, there is no operation, or no node matches. Only the
    first operation and its first top-level field are considered."""
    if not request_body_text:
        return None
    try:
        envelope = json.loads(request_body_text)
    except ValueError:
        return None
    query_text = envelope.get("query") if isinstance(envelope, dict) else None
    if not isinstance(query_text, str):
        return None
    try:
        document = parse(query_text)
    except GraphQLSyntaxError:
        return None
    for definition in document.definitions:
        if not isinstance(definition, OperationDefinitionNode):
            continue
        type_name = definition.operation.value.capitalize()  # "query" -> "Query", "mutation" -> "Mutation"
        if not definition.selection_set.selections:
            return None
        first_selection = definition.selection_set.selections[0]
        if not isinstance(first_selection, FieldNode):
            return None
        field_name_node = getattr(first_selection, "name", None)
        if field_name_node is None:
            return None
        field_name = field_name_node.value
        for node in nodes:
            if node.get("type_name") == type_name and node.get("field_name") == field_name:
                return node
        return None
    return None
