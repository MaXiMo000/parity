"""OpenAPI 3.x ingestion: fetch a spec, validate it, and flatten its
operations into node data with every local `$ref` resolved inline, so a
node's schemas are usable without the whole document. Local `#/...`
pointers only; external file or URL refs are not followed."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote, urlparse

from openapi_spec_validator import validate

from app.proxy.ssrf_guard import send_pinned

_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


class OpenAPIFetchError(Exception):
    pass


class OpenAPIValidationError(Exception):
    pass


def fetch_spec(source: str) -> dict[str, Any]:
    """`source` is a URL. Raises OpenAPIFetchError on any network
    failure, an unsafe/unresolvable target (at either the original URL
    or a redirect hop), a non-200 response, or an unparseable body (JSON
    or YAML, real specs are published as either)."""
    resp = send_pinned("GET", source, OpenAPIFetchError)
    if resp.status_code != 200:
        raise OpenAPIFetchError(f"{source} returned HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError:
        pass
    try:
        import yaml

        return yaml.safe_load(resp.text)
    except Exception as exc:  # noqa: BLE001 -- any YAML parse failure is a fetch-shaped failure here
        raise OpenAPIFetchError(f"{source} is neither valid JSON nor YAML") from exc


def extract_base_path(spec: dict[str, Any]) -> str:
    """Returns the path component of the spec's first `servers` entry
    (e.g. "/api/v3"), or "" if there's no servers entry or its url has no
    path component. A real request's full path must have this prefix
    stripped before matching against a Node's path_template, which is
    stored relative to this base (Petstore's servers[0].url is "/api/v3")."""
    servers = spec.get("servers") or []
    if not servers:
        return ""
    url = servers[0].get("url", "")
    return urlparse(url).path.rstrip("/")


def _resolve_refs(node: Any, root: dict[str, Any], seen: frozenset[str] = frozenset()) -> Any:
    """Recursively replaces every local `$ref` pointer with the fragment
    it points to. `seen` guards against a genuinely recursive schema
    (e.g. a tree-shaped type referencing itself) turning into infinite
    recursion -- a ref already being resolved higher up the same branch
    is left as a pointer rather than expanded again."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            if ref in seen:
                return {"$ref": ref}  # break the cycle, leave the pointer
            target: Any = root
            try:
                for part in ref[2:].split("/"):
                    token = unquote(part).replace("~1", "/").replace("~0", "~")  # RFC 6901
                    target = target[int(token)] if isinstance(target, list) else target[token]
            except (KeyError, IndexError, ValueError, TypeError):
                return {"$ref": ref}  # unresolvable: leave the pointer for the check to report
            return _resolve_refs(target, root, seen | {ref})
        return {k: _resolve_refs(v, root, seen) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve_refs(v, root, seen) for v in node]
    return node


_COMPOSITION = ("allOf", "anyOf", "oneOf", "not")


def _nullable_to_json_schema(node: Any) -> Any:
    """Rewrites OpenAPI 3.0's `nullable: true`, which JSON Schema ignores,
    as an explicit null type. A schema that composes others (`allOf` etc.,
    whose parts would still reject null) or has no `type` is wrapped in
    anyOf with null, the reading most generators intend."""
    if isinstance(node, list):
        return [_nullable_to_json_schema(v) for v in node]
    if not isinstance(node, dict):
        return node
    out = {k: _nullable_to_json_schema(v) for k, v in node.items()}
    if out.get("nullable") is not True:
        return out
    del out["nullable"]
    if isinstance(out.get("type"), str) and not any(k in out for k in _COMPOSITION):
        out["type"] = [out["type"], "null"]
        if isinstance(out.get("enum"), list) and None not in out["enum"]:
            out["enum"] = [*out["enum"], None]
        return out
    return {"anyOf": [out, {"type": "null"}]}


def media_type(content_type: str) -> str:
    """The bare, lower-case media type of a Content-Type value or content key."""
    return content_type.split(";")[0].strip().lower()


def is_json_media_type(media: str) -> bool:
    return media == "application/json" or media.endswith("+json")


def json_body_schema(obj: dict[str, Any], spec: dict[str, Any], media: str = "application/json") -> dict | None:
    """The JSON Schema a $ref-resolved response or requestBody object
    declares for a JSON body of type `media`: that exact entry, else the
    first JSON entry, else a wildcard entry. None if there is none. 3.1
    schemas are JSON Schema already; 3.0 schemas get `nullable` rewritten."""
    entries = {media_type(k): v for k, v in (obj.get("content") or {}).items()}
    keys = (media, *filter(is_json_media_type, entries), "application/*", "*/*")
    schema = next((entries[k]["schema"] for k in keys if entries.get(k, {}).get("schema") is not None), None)
    if schema is None:
        return None
    return _nullable_to_json_schema(schema) if str(spec.get("openapi", "")).startswith("3.0") else schema


def declared_response(spec: dict[str, Any], path_template: str, method: str, status_code: int) -> tuple[str | None, dict[str, Any]]:
    """The response an operation declares for `status_code`: the exact
    code, then its range ("4XX"), then "default". Returns (the matching
    key, the resolved response object); the key is None when the status is
    not declared at all."""
    operation = (spec.get("paths", {}).get(path_template) or {}).get(method.lower()) or {}
    responses = {k.upper(): (k, v) for k, v in (operation.get("responses") or {}).items()}
    for key in (str(status_code), f"{status_code // 100}XX", "DEFAULT"):
        if key in responses:
            declared_key, response_obj = responses[key]
            return declared_key, _resolve_refs(response_obj, spec)
    return None, {}


def _first_2xx_response_schema(responses: dict[str, Any], spec: dict[str, Any]) -> dict | None:
    for status in sorted(responses):
        if status.startswith("2"):
            return json_body_schema(_resolve_refs(responses[status], spec), spec)
    return None


def parse_openapi(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Returns a flat list of node dicts (no `id` -- the caller/DB assigns
    that), one per (path, method) operation. Raises OpenAPIValidationError
    if the spec doesn't validate as real OpenAPI 3.x."""
    try:
        validate(spec)
    except Exception as exc:  # noqa: BLE001 -- a missing version key raises ValidatorDetectError
        # and a malformed spec raises OpenAPIValidationError; they share no
        # base class but Exception.
        raise OpenAPIValidationError(f"not a valid OpenAPI document: {exc}") from exc

    nodes: list[dict[str, Any]] = []
    for path, path_item in spec.get("paths", {}).items():
        for method in _HTTP_METHODS:
            op = path_item.get(method)
            if op is None:
                continue
            operation_id = op.get("operationId") or f"{method}_{path}".replace("/", "_").replace("{", "").replace("}", "")
            # requestBody can itself be a `$ref`, so resolve it first.
            request_body_obj = _resolve_refs(op.get("requestBody") or {}, spec)
            request_schema = json_body_schema(request_body_obj, spec)
            # Shown in the UI; drift checks select the schema by status code.
            response_schema = _first_2xx_response_schema(op.get("responses", {}), spec)

            nodes.append({
                "kind": "rest_operation",
                "method": method.upper(),
                "path_template": path,
                "operation_id": operation_id,
                "type_name": None,
                "field_name": None,
                "declared_request_schema": request_schema,
                "declared_response_schema": response_schema,
            })
    return nodes
