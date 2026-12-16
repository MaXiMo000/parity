import json

from app.drift.rest import check_rest_drift

PET = {
    "type": "object",
    "required": ["id", "name"],
    "properties": {
        "id": {"type": "integer"},
        "name": {"type": "string"},
        "nickname": {"type": "string", "nullable": True},
        "status": {"type": "string", "enum": ["available", "sold"], "nullable": True},
        "owner": {"allOf": [{"$ref": "#/components/schemas/Owner"}], "nullable": True},
    },
}
ERROR = {"type": "object", "required": ["message"], "properties": {"message": {"type": "string"}}}


def _spec(responses: dict, openapi: str = "3.0.3") -> dict:
    return {
        "openapi": openapi,
        "paths": {"/pets/{id}": {"get": {"responses": responses}}},
        "components": {"schemas": {"Owner": {"type": "object", "properties": {"name": {"type": "string"}}}}},
    }


def _json(schema: dict, media_type: str = "application/json") -> dict:
    return {"description": "x", "content": {media_type: {"schema": schema}}}


SPEC_30 = _spec({"200": _json(PET), "404": _json(ERROR)})


def check(spec: dict, status_code: int, body, content_type: str | None = "application/json") -> tuple[str, str | None]:
    text = body if isinstance(body, str) or body is None else json.dumps(body)
    return check_rest_drift(spec, "/pets/{id}", "GET", status_code, content_type, text)


def test_matching_response_is_matched():
    assert check(SPEC_30, 200, {"id": 1, "name": "Fido"}) == ("matched", None)


def test_wrong_type_is_violated_with_a_path_and_the_declared_status():
    status, detail = check(SPEC_30, 200, {"id": "not-an-int", "name": "Fido"})
    assert status == "violated"
    assert "$.id" in detail and "integer" in detail and "declared as 200" in detail


def test_missing_required_field_is_violated():
    status, detail = check(SPEC_30, 200, {"id": 1})
    assert status == "violated"
    assert "name" in detail


def test_non_json_body_is_violated():
    status, detail = check(SPEC_30, 200, "not json at all")
    assert status == "violated"
    assert "not valid JSON" in detail


# OpenAPI 3.0 `nullable: true` (jsonschema ignores the keyword on its own).

def test_null_in_a_3_0_nullable_field_is_matched():
    # Previously a false positive: `nickname: null` was reported as violated.
    assert check(SPEC_30, 200, {"id": 1, "name": "Fido", "nickname": None}) == ("matched", None)


def test_null_in_a_3_0_nullable_enum_is_matched():
    assert check(SPEC_30, 200, {"id": 1, "name": "Fido", "status": None})[0] == "matched"


def test_null_in_a_3_0_nullable_composed_schema_is_matched():
    assert check(SPEC_30, 200, {"id": 1, "name": "Fido", "owner": None})[0] == "matched"
    status, _ = check(SPEC_30, 200, {"id": 1, "name": "Fido", "owner": {"name": 7}})
    assert status == "violated"


def test_null_in_a_3_0_nullable_schema_with_composition_is_matched():
    # Previously `type: [object, null]` was added beside allOf, whose part
    # still said `type: object`, so null was rejected.
    composed = {"type": "object", "nullable": True, "allOf": [{"$ref": "#/components/schemas/Owner"}]}
    spec = _spec({"200": _json({"type": "object", "properties": {"owner": composed}})})
    assert check(spec, 200, {"owner": None}) == ("matched", None)
    assert check(spec, 200, {"owner": {"name": 1}})[0] == "violated"


def test_escaped_json_pointer_refs_are_resolved():
    spec = _spec({"200": {"$ref": "#/components/responses/pets~1one"}})
    spec["components"]["responses"] = {"pets/one": _json(PET)}
    assert check(spec, 200, {"id": "x", "name": "Fido"})[0] == "violated"


def test_null_in_a_non_nullable_field_is_still_violated():
    status, detail = check(SPEC_30, 200, {"id": 1, "name": None})
    assert status == "violated"
    assert "$.name" in detail


def test_a_nullable_field_still_rejects_the_wrong_type():
    status, _ = check(SPEC_30, 200, {"id": 1, "name": "Fido", "nickname": 5})
    assert status == "violated"


# OpenAPI 3.1 type arrays are plain JSON Schema.

def test_3_1_null_type_array_is_matched_and_nullable_keyword_is_not_special():
    pet_31 = {
        "type": "object",
        "properties": {"nickname": {"type": ["string", "null"]}, "legacy": {"type": "string", "nullable": True}},
    }
    spec = _spec({"200": _json(pet_31)}, openapi="3.1.0")
    assert check(spec, 200, {"nickname": None})[0] == "matched"
    assert check(spec, 200, {"nickname": 3})[0] == "violated"
    # `nullable` is not a 3.1 keyword, so it must not make a field nullable.
    assert check(spec, 200, {"legacy": None})[0] == "violated"


# The response is checked against the schema declared for its own status.

def test_an_undeclared_status_is_violated():
    # Previously unverified: every non-2xx response was skipped.
    status, detail = check(SPEC_30, 500, {"message": "boom"})
    assert status == "violated"
    assert "500" in detail and "not a declared response" in detail


def test_a_2xx_status_that_is_not_declared_is_violated():
    # Previously a false negative: a 201 was checked against the 200 schema.
    status, detail = check(SPEC_30, 201, {"id": 1, "name": "Fido"})
    assert status == "violated"
    assert "201" in detail


def test_each_2xx_status_uses_its_own_schema():
    # Previously a false positive: a 201 was checked against the 200 schema.
    spec = _spec({"200": _json(PET), "201": _json({"type": "object", "required": ["created"]})})
    assert check(spec, 201, {"created": True}) == ("matched", None)


def test_a_declared_error_response_is_checked_against_its_schema():
    # Previously unverified whatever the body was.
    assert check(SPEC_30, 404, {"message": "no such pet"}) == ("matched", None)
    status, detail = check(SPEC_30, 404, {"msg": "no such pet"})
    assert status == "violated"
    assert "message" in detail and "declared as 404" in detail


def test_a_status_range_and_default_are_used_when_no_exact_code_matches():
    spec = _spec({"200": _json(PET), "4XX": _json(ERROR), "default": _json({"type": "object", "required": ["code"]})})
    assert check(spec, 418, {"message": "teapot"}) == ("matched", None)
    status, detail = check(spec, 503, {"message": "down"})
    assert status == "violated"
    assert "declared as default" in detail


def test_a_status_declared_without_a_body_is_matched():
    # Previously a 204 was always unverified.
    spec = _spec({"200": _json(PET), "204": {"description": "deleted"}})
    status, detail = check(spec, 204, None)
    assert status == "matched"
    assert "no response body" in detail


# The response's Content-Type picks the declared body it is checked against.

def test_a_declared_non_json_body_is_unverified_not_a_json_error():
    # Petstore declares XML too; an XML reply is not "invalid JSON".
    spec = _spec({"200": {"description": "x", "content": {"application/json": {"schema": PET}, "application/xml": {"schema": PET}}}})
    status, detail = check(spec, 200, "<pet/>", content_type="application/xml; charset=utf-8")
    assert status == "unverified_no_schema"
    assert "only JSON bodies are checked" in detail


def test_an_undeclared_content_type_is_violated():
    status, detail = check(SPEC_30, 200, "<html/>", content_type="text/html")
    assert status == "violated"
    assert detail == "Content-Type text/html is not declared for 200 (declared: application/json)"
    xml_only = _spec({"200": {"description": "x", "content": {"application/xml": {"schema": PET}}}})
    assert check(xml_only, 200, {"id": 1, "name": "Fido"})[0] == "violated"


def test_a_response_without_a_content_type_is_checked_as_json():
    assert check(SPEC_30, 200, {"id": "x", "name": "Fido"}, content_type=None)[0] == "violated"


def test_json_media_types_with_parameters_or_a_json_suffix_are_checked():
    spec = _spec({
        "200": _json(PET, "application/json; charset=utf-8"),
        "400": _json(ERROR, "application/problem+json"),
    })
    assert check(spec, 200, {"id": "x", "name": "Fido"}, content_type="application/json; charset=utf-8")[0] == "violated"
    assert check(spec, 400, {"message": "bad"}, content_type="application/problem+json") == ("matched", None)


def test_each_json_media_type_uses_its_own_schema():
    spec = _spec({"400": {"description": "x", "content": {
        "application/json": {"schema": PET},
        "application/problem+json": {"schema": ERROR},
    }}})
    assert check(spec, 400, {"message": "bad"}, content_type="application/problem+json") == ("matched", None)


def test_a_wildcard_media_type_schema_is_used_for_json():
    spec = _spec({"200": _json(PET, "*/*")})
    assert check(spec, 200, {"id": "x", "name": "Fido"})[0] == "violated"
    assert check(spec, 200, {"id": 1, "name": "Fido"}) == ("matched", None)



def test_a_response_object_given_as_a_ref_is_resolved():
    spec = _spec({"200": {"$ref": "#/components/responses/PetResponse"}})
    spec["components"]["responses"] = {"PetResponse": _json(PET)}
    assert check(spec, 200, {"id": "x", "name": "Fido"})[0] == "violated"


def test_a_dangling_ref_in_the_declared_schema_is_unverified_not_a_crash():
    # The shape openapi.py's cycle guard leaves for a self-referencing
    # schema: the pointer doesn't resolve against this fragment alone.
    spec = _spec({"200": _json({"type": "object", "properties": {"reply": {"$ref": "#/components/schemas/Missing"}}})})
    spec["components"]["schemas"]["Missing"] = {"$ref": "#/components/schemas/Missing"}
    status, detail = check(spec, 200, {"reply": {}})
    assert status == "unverified_no_schema"
    assert detail is not None
