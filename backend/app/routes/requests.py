"""Request execution: fires a request through the SSRF-guarded proxy,
matches it to a REST or GraphQL node, checks the response against that
node's declared contract, and stores Request/Response/DriftFinding with
sensitive headers redacted."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Request as FastAPIRequest
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, get_owned_workspace, require_csrf
from app.crypto import CredentialDecryptionError, decrypt_credential
from app.db import get_session
from app.demo import DEMO_POOL_LIMIT, demo_send_refusal, is_demo_user, outside_demo_pool
from app.drift.graphql import check_graphql_drift
from app.drift.rest import check_rest_drift
from app.matching import match_graphql_node, match_rest_node, same_declared_host
from app.models import DriftFinding, Node, Request, Response, User, Workspace
from app.proxy.client import ProxyError, fire_request
from app.ratelimit import limiter
from app.redact import redact_headers
from app.schemas import SendRequestRequest

router = APIRouter(prefix="/api/workspaces", tags=["requests"])


def _safe_json(text: str | None) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


@router.post("/{workspace_id}/requests", status_code=201, dependencies=[Depends(require_csrf)])
# Limited because each call sends outbound traffic to a third party.
# Starlette's Request is imported as FastAPIRequest; `Request` is the model.
# Limits are checked in registration order (the innermost decorator first):
# a request the per-client limit rejects must not count against the pool.
@limiter.limit(DEMO_POOL_LIMIT, key_func=lambda: "demo-pool", exempt_when=outside_demo_pool)
@limiter.limit("20/minute")
def send_request(request: FastAPIRequest, workspace_id: str, payload: SendRequestRequest, session: Session = Depends(get_session), current_user: User = Depends(get_current_user)) -> dict:
    workspace = get_owned_workspace(workspace_id, current_user, session)
    demo = is_demo_user(current_user)
    if demo and (refusal := demo_send_refusal(workspace, payload.method, payload.url)):
        raise HTTPException(status_code=403, detail=refusal)

    method = payload.method
    url = payload.url
    headers = payload.headers
    req_body = payload.body

    extra_sensitive_headers: frozenset[str] = frozenset()
    if workspace.encrypted_credential and workspace.credential_header_name:
        if not any(h.lower() == workspace.credential_header_name.lower() for h in headers):
            try:
                headers = {**headers, workspace.credential_header_name: decrypt_credential(workspace.encrypted_credential)}
                extra_sensitive_headers = frozenset({workspace.credential_header_name.lower()})
            except CredentialDecryptionError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc

    try:
        # A demo send never leaves the declared origin, not even by redirect.
        resp, latency_ms = fire_request(
            method, url, headers, req_body, extra_sensitive_headers=extra_sensitive_headers, follow_redirect=not demo,
        )
    except ProxyError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    node: Node | None = None
    # A request sent anywhere but the workspace's declared host never
    # matches a node, however well its path or body lines up.
    if same_declared_host(url, workspace.schema_source):
        if workspace.schema_kind == "openapi":
            node_dicts = [
                {"id": n.id, "method": n.method, "path_template": n.path_template}
                for n in workspace.nodes
            ]
            matched = match_rest_node(node_dicts, method, url, workspace.base_path)
            if matched:
                node = session.get(Node, matched["id"])
        elif workspace.schema_kind == "graphql":
            graphql_node_dicts = [
                {"id": n.id, "type_name": n.type_name, "field_name": n.field_name}
                for n in workspace.nodes
            ]
            graphql_matched = match_graphql_node(graphql_node_dicts, req_body)
            if graphql_matched:
                node = session.get(Node, graphql_matched["id"])

    if node is None:
        status, detail = "unverified_no_match", None
    elif node.kind == "rest_operation":
        status, detail = check_rest_drift(
            workspace.raw_schema, node.path_template, node.method, resp.status_code, resp.headers.get("content-type"), resp.text,
        )
    elif 200 <= resp.status_code < 300:
        status, detail = check_graphql_drift(workspace.raw_schema, req_body, resp.text)
    else:
        # A GraphQL schema declares no HTTP statuses to check against.
        status, detail = "unverified_no_schema", f"HTTP {resp.status_code} from a GraphQL endpoint; GraphQL schemas declare no HTTP statuses"

    request_id = response_id = finding_id = None
    if not demo:  # demo requests are checked but never stored
        persisted_headers = redact_headers(headers)
        if workspace.credential_header_name:
            # redact_headers knows a fixed set of names; the workspace's own
            # credential header (e.g. Petstore's "api_key") must be redacted too.
            for _key in list(persisted_headers):
                if _key.lower() == workspace.credential_header_name.lower():
                    persisted_headers[_key] = "[REDACTED]"

        request_row = Request(
            workspace_id=workspace.id, node_id=node.id if node else None,
            method=method.upper(), url=url, headers=persisted_headers, body=req_body,
        )
        session.add(request_row)
        session.flush()
        response_row = Response(
            request_id=request_row.id, status_code=resp.status_code,
            headers=redact_headers(dict(resp.headers)), body=resp.text, latency_ms=latency_ms,
        )
        session.add(response_row)
        session.flush()
        drift_row = DriftFinding(response_id=response_row.id, node_id=node.id if node else None, status=status, detail=detail)
        session.add(drift_row)
        if node is not None:
            node.call_count += 1
        session.commit()
        request_id, response_id, finding_id = request_row.id, response_row.id, drift_row.id

    return {
        "request": {"id": request_id, "node_id": node.id if node else None, "method": method.upper(), "url": url},
        "response": {"id": response_id, "status_code": resp.status_code, "body": _safe_json(resp.text), "latency_ms": latency_ms},
        "drift_finding": {"id": finding_id, "status": status, "detail": detail},
    }


@router.get("/{workspace_id}/requests")
def list_requests(workspace_id: str, session: Session = Depends(get_session), current_user: User = Depends(get_current_user)) -> list[dict]:
    workspace = get_owned_workspace(workspace_id, current_user, session)
    rows = (
        session.query(Request)
        .filter(Request.workspace_id == workspace_id)
        .order_by(Request.sent_at.desc())
        .all()
    )
    return [
        {"id": r.id, "node_id": r.node_id, "method": r.method, "url": r.url, "sent_at": r.sent_at.isoformat()}
        for r in rows
    ]


@router.get("/{workspace_id}/nodes/{node_id}/history")
def node_history(workspace_id: str, node_id: str, session: Session = Depends(get_session), current_user: User = Depends(get_current_user)) -> list[dict]:
    get_owned_workspace(workspace_id, current_user, session)  # 404s before even checking the node exists, if the workspace isn't the caller's
    try:
        uuid.UUID(node_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="unknown node id")
    node = session.get(Node, node_id)
    if node is None or node.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="unknown node id")
    rows = (
        session.query(DriftFinding)
        .filter(DriftFinding.node_id == node_id)
        .order_by(DriftFinding.created_at.desc())
        .all()
    )
    return [
        {"id": f.id, "status": f.status, "detail": f.detail, "created_at": f.created_at.isoformat()}
        for f in rows
    ]
