"""Workspace routes: create a workspace from an OpenAPI or GraphQL schema
(fetched by URL or pasted), list and read workspaces, and set or clear the
workspace's stored credential."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, get_owned_workspace, require_csrf
from app.crypto import encrypt_credential
from app.db import get_session
from app.demo import require_writable
from app.edges import compute_rest_edges
from app.graphql_edges import compute_graphql_edges
from app.models import User, Workspace
from app.ratelimit import limiter
from app.schema.build import build_workspace
from app.schema.graphql import GraphQLFetchError, GraphQLValidationError, build_graphql_schema, example_query, fetch_introspection
from app.schema.openapi import OpenAPIFetchError, OpenAPIValidationError, fetch_spec
from app.schemas import CreateWorkspaceRequest, SetCredentialRequest

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


@router.post("", status_code=201, dependencies=[Depends(require_csrf)])
# Fetches a remote schema URL on the caller's behalf, so it is limited like
# the request proxy.
@limiter.limit("10/minute")
def create_workspace(request: Request, payload: CreateWorkspaceRequest, session: Session = Depends(get_session), current_user: User = Depends(get_current_user)) -> dict:
    require_writable(current_user)
    url = payload.schema_source_url
    raw = payload.raw_schema

    if payload.schema_kind == "openapi":
        if url:
            try:
                spec = fetch_spec(url)
            except OpenAPIFetchError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        else:
            spec = raw
    else:
        if url:
            try:
                spec = fetch_introspection(url)
            except GraphQLFetchError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        else:
            if not isinstance(raw, str):
                raise HTTPException(
                    status_code=422, detail="raw_schema for schema_kind='graphql' must be an SDL string"
                )
            spec = raw

    try:
        workspace = build_workspace(current_user.id, payload.name, payload.schema_kind, url or "pasted", spec)
    except OpenAPIValidationError as exc:
        raise HTTPException(status_code=422, detail=f"invalid OpenAPI spec: {exc}") from exc
    except GraphQLValidationError as exc:
        raise HTTPException(status_code=422, detail=f"invalid GraphQL schema: {exc}") from exc
    session.add(workspace)
    session.commit()

    return {"id": workspace.id, "name": workspace.name, "schema_kind": workspace.schema_kind,
            "node_count": len(workspace.nodes)}


@router.get("")
def list_workspaces(session: Session = Depends(get_session), current_user: User = Depends(get_current_user)) -> list[dict]:
    rows = session.query(Workspace).filter(Workspace.user_id == current_user.id).all()
    return [{"id": w.id, "name": w.name, "schema_kind": w.schema_kind} for w in rows]


@router.get("/{workspace_id}")
def get_workspace(workspace_id: str, session: Session = Depends(get_session), current_user: User = Depends(get_current_user)) -> dict:
    workspace = get_owned_workspace(workspace_id, current_user, session)

    # A starter query per GraphQL field, pre-filled by the request builder.
    schema = build_graphql_schema(workspace.raw_schema) if workspace.schema_kind == "graphql" else None
    node_dicts = [
        {
            "id": n.id, "kind": n.kind, "method": n.method, "path_template": n.path_template,
            "operation_id": n.operation_id, "type_name": n.type_name, "field_name": n.field_name,
            "declared_request_schema": n.declared_request_schema,
            "declared_response_schema": n.declared_response_schema, "call_count": n.call_count,
            "example_query": example_query(schema, n.type_name, n.field_name) if schema else None,
        }
        for n in workspace.nodes
    ]
    edges = compute_rest_edges([
        {"id": n["id"], "path_template": n["path_template"]}
        for n in node_dicts if n["path_template"] is not None
    ])
    virtual_nodes: list[dict] = []
    if workspace.schema_kind == "graphql":
        # compute_rest_edges yields nothing for GraphQL nodes (no
        # path_template), so these are the only edges.
        graphql_edges, virtual_nodes = compute_graphql_edges([
            {"id": n["id"], "type_name": n["type_name"], "field_name": n["field_name"],
             "declared_response_schema": n["declared_response_schema"]}
            for n in node_dicts
        ])
        edges = [*edges, *graphql_edges]

    return {
        "id": workspace.id, "name": workspace.name, "schema_kind": workspace.schema_kind,
        "base_path": workspace.base_path, "schema_source": workspace.schema_source,
        "has_credential": workspace.encrypted_credential is not None,
        "credential_header_name": workspace.credential_header_name,
        "nodes": node_dicts,
        "edges": [{"from_node": a, "to_node": b} for a, b in edges],
        "virtual_nodes": virtual_nodes,
    }


@router.put("/{workspace_id}/credential", dependencies=[Depends(require_csrf)])
def set_credential(workspace_id: str, payload: SetCredentialRequest, session: Session = Depends(get_session), current_user: User = Depends(get_current_user)) -> dict:
    require_writable(current_user)
    workspace = get_owned_workspace(workspace_id, current_user, session)
    workspace.credential_header_name = payload.header_name
    workspace.encrypted_credential = encrypt_credential(payload.value)
    session.commit()
    return {"status": "ok"}


@router.delete("/{workspace_id}/credential", dependencies=[Depends(require_csrf)])
def clear_credential(workspace_id: str, session: Session = Depends(get_session), current_user: User = Depends(get_current_user)) -> dict:
    require_writable(current_user)
    workspace = get_owned_workspace(workspace_id, current_user, session)
    workspace.credential_header_name = None
    workspace.encrypted_credential = None
    session.commit()
    return {"status": "ok"}
