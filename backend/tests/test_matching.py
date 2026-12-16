import json

from app.matching import match_rest_node, same_declared_host

NODES = [
    {"id": "findByStatus", "method": "GET", "path_template": "/pet/findByStatus"},
    {"id": "findByTags", "method": "GET", "path_template": "/pet/findByTags"},
    {"id": "getPetById", "method": "GET", "path_template": "/pet/{petId}"},
    {"id": "addPet", "method": "POST", "path_template": "/pet"},
]


def test_literal_segment_beats_a_template_at_the_same_position():
    result = match_rest_node(NODES, "GET", "https://api.example.com/api/v3/pet/findByStatus", "/api/v3")
    assert result["id"] == "findByStatus"


def test_a_real_id_matches_the_template_node():
    result = match_rest_node(NODES, "GET", "https://api.example.com/api/v3/pet/123", "/api/v3")
    assert result["id"] == "getPetById"


def test_matches_by_method_too_not_only_path():
    result = match_rest_node(NODES, "POST", "https://api.example.com/api/v3/pet", "/api/v3")
    assert result["id"] == "addPet"


def test_no_match_on_segment_count_mismatch():
    assert match_rest_node(NODES, "GET", "https://api.example.com/api/v3/pet/1/extra", "/api/v3") is None


def test_no_match_when_no_node_has_that_method():
    assert match_rest_node(NODES, "DELETE", "https://api.example.com/api/v3/pet/1", "/api/v3") is None


def test_empty_base_path_still_matches_a_request_with_no_prefix():
    nodes = [{"id": "root", "method": "GET", "path_template": "/pets"}]
    result = match_rest_node(nodes, "GET", "https://api.example.com/pets", "")
    assert result["id"] == "root"


from app.matching import match_graphql_node

GRAPHQL_NODES = [
    {"id": "queryPet", "type_name": "Query", "field_name": "pet"},
    {"id": "queryPets", "type_name": "Query", "field_name": "pets"},
    {"id": "mutationAddPet", "type_name": "Mutation", "field_name": "addPet"},
]


def test_matches_a_real_query_by_operation_and_field():
    import json
    body = json.dumps({"query": "{ pet(id: 1) { name } }"})
    result = match_graphql_node(GRAPHQL_NODES, body)
    assert result["id"] == "queryPet"


def test_matches_an_explicit_mutation():
    import json
    body = json.dumps({"query": "mutation { addPet(name: \"Rex\") { id } }"})
    result = match_graphql_node(GRAPHQL_NODES, body)
    assert result["id"] == "mutationAddPet"


def test_no_match_when_the_field_is_unknown():
    import json
    body = json.dumps({"query": "{ totallyUnknownField }"})
    assert match_graphql_node(GRAPHQL_NODES, body) is None


def test_no_match_on_malformed_graphql():
    import json
    body = json.dumps({"query": "not valid graphql {{{"})
    assert match_graphql_node(GRAPHQL_NODES, body) is None


def test_no_match_when_body_is_not_json():
    assert match_graphql_node(GRAPHQL_NODES, "not json at all") is None


def test_no_match_when_body_has_no_query_field():
    import json
    assert match_graphql_node(GRAPHQL_NODES, json.dumps({"notQuery": "x"})) is None


def test_no_match_when_body_is_empty():
    assert match_graphql_node(GRAPHQL_NODES, None) is None
    assert match_graphql_node(GRAPHQL_NODES, "") is None


def test_a_fragment_spread_as_the_first_selection_does_not_false_match():
    import json
    body = json.dumps({"query": "{ ...petFrag } fragment petFrag on Query { pet { name } }"})
    assert match_graphql_node(GRAPHQL_NODES, body) is None


def test_same_declared_host_matches_the_real_declared_api_host():
    assert same_declared_host(
        "https://petstore3.swagger.io/api/v3/pet/1",
        "https://petstore3.swagger.io/api/v3/openapi.json",
    ) is True


def test_same_declared_host_rejects_an_unrelated_host():
    assert same_declared_host(
        "https://totally-unrelated.example/pet/1",
        "https://petstore3.swagger.io/api/v3/openapi.json",
    ) is False


def test_same_declared_host_is_case_insensitive():
    assert same_declared_host(
        "https://PetStore3.Swagger.IO/api/v3/pet/1",
        "https://petstore3.swagger.io/api/v3/openapi.json",
    ) is True


def test_same_declared_host_never_blocks_a_pasted_schema_with_no_real_source_url():
    # Workspace.schema_source is the literal string "pasted" for any
    # workspace created from raw/uploaded schema text -- there's no real
    # source URL to compare against, so this must not invent a false
    # rejection.
    assert same_declared_host("https://api.example.com/pet/1", "pasted") is True


def test_same_declared_host_rejects_a_request_url_with_no_discernible_host():
    assert same_declared_host("not-a-url", "https://petstore3.swagger.io/api/v3/openapi.json") is False


def test_operation_name_selects_the_operation_the_server_runs():
    body = json.dumps({"query": "query A { pets } query B { pet(id: 1) }", "operationName": "B"})
    assert match_graphql_node(GRAPHQL_NODES, body)["field_name"] == "pet"


def test_several_operations_without_an_operation_name_do_not_match():
    body = json.dumps({"query": "query A { pets } query B { pet(id: 1) }"})
    assert match_graphql_node(GRAPHQL_NODES, body) is None


def test_an_unknown_operation_name_does_not_match():
    body = json.dumps({"query": "query A { pets }", "operationName": "Z"})
    assert match_graphql_node(GRAPHQL_NODES, body) is None
