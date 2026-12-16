import json
import time
from pathlib import Path

from app.drift.graphql import check_graphql_drift

SDL = """
scalar JSON
enum Status { ACTIVE RETIRED }
interface Node { id: ID! }
type Language implements Node { id: ID! name: String rtl: Boolean! }
type Country implements Node {
  id: ID!
  name: String!
  capital: String
  population: Int
  status: Status
  meta: JSON
  languages: [Language!]!
}
union SearchResult = Country | Language
type Query {
  country(code: ID!): Country
  countries: [Country!]!
  node(id: ID!): Node
  search(q: String!): [SearchResult!]!
  count: Int!
}
"""


def check(query: str, response: dict | str, schema=SDL, variables: dict | None = None) -> tuple[str, str | None]:
    request = json.dumps({"query": query, "variables": variables or {}})
    return check_graphql_drift(schema, request, response if isinstance(response, str) else json.dumps(response))


def test_a_matching_nested_response_is_matched():
    q = '{ country(code: "FR") { name capital languages { name rtl } } }'
    data = {"country": {"name": "France", "capital": None, "languages": [{"name": "French", "rtl": False}]}}
    assert check(q, {"data": data}) == ("matched", None)


def test_a_nullable_root_field_may_be_null():
    assert check('{ country(code: "XX") { name } }', {"data": {"country": None}}) == ("matched", None)


# Nullability below the root field: previously only the root field's own
# type was known, so every one of these was a false negative.

def test_null_in_a_nested_non_null_field_is_violated():
    status, detail = check('{ country(code: "FR") { name } }', {"data": {"country": {"name": None}}})
    assert status == "violated"
    assert detail == "data.country.name: null, but the schema declares String! (non-null)"


def test_null_item_in_a_list_of_non_null_items_is_violated():
    q = '{ country(code: "FR") { languages { name } } }'
    status, detail = check(q, {"data": {"country": {"languages": [None]}}})
    assert status == "violated"
    assert "data.country.languages[0]" in detail


def test_a_non_null_root_list_cannot_be_null():
    status, detail = check("{ countries { name } }", {"data": {"countries": None}})
    assert status == "violated"
    assert "[Country!]!" in detail


def test_a_selected_field_missing_from_the_response_is_violated():
    status, detail = check('{ country(code: "FR") { name capital } }', {"data": {"country": {"name": "France"}}})
    assert status == "violated"
    assert detail == "data.country.capital: selected but missing from the response"


def test_a_wrong_nested_scalar_is_violated():
    q = '{ country(code: "FR") { languages { rtl } } }'
    status, detail = check(q, {"data": {"country": {"languages": [{"rtl": "no"}]}}})
    assert status == "violated"
    assert "expected Boolean" in detail


def test_an_unknown_enum_value_is_violated():
    # Previously any string passed where an enum was declared.
    status, detail = check('{ country(code: "FR") { status } }', {"data": {"country": {"status": "DORMANT"}}})
    assert status == "violated"
    assert "enum Status" in detail


def test_a_string_where_an_object_is_declared_is_violated():
    # Previously accepted, since an object and an enum looked alike.
    status, detail = check('{ country(code: "FR") { name } }', {"data": {"country": "France"}})
    assert status == "violated"
    assert "expected an object (Country)" in detail


def test_an_int_outside_32_bits_is_violated():
    status, _ = check('{ country(code: "FR") { population } }', {"data": {"country": {"population": 2**31}}})
    assert status == "violated"


def test_a_custom_scalar_accepts_any_json_value():
    assert check('{ country(code: "FR") { meta } }', {"data": {"country": {"meta": {"any": [1, "x"]}}}})[0] == "matched"


def test_aliases_are_followed():
    status, detail = check('{ c: country(code: "FR") { n: name } }', {"data": {"c": {"n": None}}})
    assert status == "violated"
    assert detail.startswith("data.c.n:")


def test_named_and_inline_fragments_are_followed():
    q = """
    query { country(code: "FR") { ...Basics ... on Country { capital } } }
    fragment Basics on Country { name }
    """
    assert check(q, {"data": {"country": {"name": "France", "capital": "Paris"}}}) == ("matched", None)
    status, detail = check(q, {"data": {"country": {"name": None, "capital": "Paris"}}})
    assert status == "violated"
    assert detail.startswith("data.country.name:")


def test_typename_picks_the_concrete_type_of_an_interface():
    q = '{ node(id: "1") { id __typename ... on Country { name } ... on Language { rtl } } }'
    assert check(q, {"data": {"node": {"id": "1", "__typename": "Country", "name": "France"}}})[0] == "matched"
    status, detail = check(q, {"data": {"node": {"id": "2", "__typename": "Language", "rtl": None}}})
    assert status == "violated"
    assert detail.startswith("data.node.rtl:")


def test_a_typename_on_an_object_type_must_name_that_type():
    status, detail = check('{ country(code: "FR") { __typename } }', {"data": {"country": {"__typename": "Language"}}})
    assert status == "violated"
    assert "expected 'Country'" in detail


def test_a_typename_that_is_not_a_possible_type_is_violated():
    q = '{ node(id: "1") { id __typename } }'
    status, detail = check(q, {"data": {"node": {"id": "1", "__typename": "Query"}}})
    assert status == "violated"
    assert "not a possible type of Node" in detail


def test_without_typename_only_the_interface_fields_are_checked():
    q = '{ node(id: "1") { id ... on Country { name } } }'
    assert check(q, {"data": {"node": {"id": "1"}}})[0] == "matched"
    assert check(q, {"data": {"node": {"id": None}}})[0] == "violated"


def test_union_members_are_checked_by_typename():
    q = '{ search(q: "fr") { __typename ... on Country { name } ... on Language { rtl } } }'
    ok = {"data": {"search": [{"__typename": "Country", "name": "France"}, {"__typename": "Language", "rtl": False}]}}
    assert check(q, ok)[0] == "matched"
    bad = {"data": {"search": [{"__typename": "Country", "name": None}]}}
    assert check(q, bad)[0] == "violated"


def test_repeated_fragment_spreads_are_expanded_once():
    # Each fragment spreads the next twice: expanding every spread would
    # take 2**22 walks; CollectFields semantics take one.
    depth = 22
    fragments = " ".join(f"fragment F{i} on Country {{ ...F{i + 1} ...F{i + 1} }}" for i in range(depth))
    q = f"{{ countries {{ ...F0 }} }} {fragments} fragment F{depth} on Country {{ name }}"
    started = time.perf_counter()
    assert check(q, {"data": {"countries": [{"name": None}]}})[0] == "violated"
    assert time.perf_counter() - started < 1


def test_fields_sharing_a_response_key_are_checked_once_with_merged_selections():
    q = '{ country(code: "FR") { languages { name } languages { rtl } } }'
    assert check(q, {"data": {"country": {"languages": [{"name": "French", "rtl": False}]}}})[0] == "matched"
    status, detail = check(q, {"data": {"country": {"languages": [{"name": "French"}]}}})
    assert status == "violated"
    assert detail == "data.country.languages[0].rtl: selected but missing from the response"


def test_a_field_selected_both_conditionally_and_unconditionally_is_required():
    q = 'query($full: Boolean!) { country(code: "FR") { capital @include(if: $full) capital } }'
    assert check(q, {"data": {"country": {}}}, variables={"full": False})[0] == "violated"


def test_operation_name_picks_the_operation_that_was_run():
    # Previously the first operation was checked: a false "missing" violation.
    q = 'query A { countries { name } } query B { count }'
    request = json.dumps({"query": q, "operationName": "B"})
    assert check_graphql_drift(SDL, request, json.dumps({"data": {"count": 3}})) == ("matched", None)


def test_a_field_under_include_or_skip_may_be_absent():
    q = 'query($full: Boolean!) { country(code: "FR") { name capital @include(if: $full) } }'
    assert check(q, {"data": {"country": {"name": "France"}}}, variables={"full": False})[0] == "matched"


# GraphQL errors.

def test_errors_with_a_null_in_a_nullable_position_are_matched_with_the_errors_reported():
    # Previously a false positive: any error alongside data was "violated".
    q = '{ country(code: "FR") { name capital } }'
    response = {"data": {"country": {"name": "France", "capital": None}}, "errors": [{"message": "capital lookup failed"}]}
    status, detail = check(q, response)
    assert status == "matched"
    assert "capital lookup failed" in detail


def test_errors_do_not_excuse_a_null_in_a_non_null_position():
    q = '{ country(code: "FR") { name } }'
    response = {"data": {"country": {"name": None}}, "errors": [{"message": "name failed"}]}
    assert check(q, response)[0] == "violated"


def test_errors_with_no_data_key_are_unverified():
    status, _ = check("{ country { name } }", {"errors": [{"message": "argument code is required"}]})
    assert status == "unverified_no_schema"


def test_errors_with_null_data_are_unverified():
    status, _ = check("{ count }", {"errors": [{"message": "boom"}], "data": None})
    assert status == "unverified_no_schema"


def test_a_query_that_does_not_validate_against_the_schema_is_unverified():
    status, detail = check("{ count { nope } }", {"data": {"count": 1}})
    assert status == "unverified_no_schema"
    assert "does not validate" in detail


def test_non_json_body_is_violated():
    status, detail = check("{ count }", "not json")
    assert status == "violated"
    assert "not valid JSON" in detail


def test_a_response_without_data_or_errors_is_violated():
    assert check("{ count }", {})[0] == "violated"


def test_an_introspection_schema_works_like_sdl():
    introspection = json.loads(
        (Path(__file__).parents[1] / "app" / "demo_specs" / "countries-graphql-introspection.json").read_text()
    )["data"]
    q = "{ countries { code name } }"
    assert check(q, {"data": {"countries": [{"code": "FR", "name": "France"}]}}, schema=introspection)[0] == "matched"
    assert check(q, {"data": {"countries": [{"code": None, "name": "France"}]}}, schema=introspection)[0] == "violated"
