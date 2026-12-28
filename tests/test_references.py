# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for the check of what the references of an IO schema point to."""

from typing import Any

import pytest
from jsonschema.exceptions import ValidationError

from ga4gh_io_schema.references import (
    LISTS_OF_SCHEMAS,
    MAPS_OF_SCHEMAS,
    SINGLE_SCHEMAS,
    check_reference_targets,
)
from ga4gh_io_schema.validator import load_profile, validate_schema
from ga4gh_io_schema.wes import EngineBinding, build_run_request

PROFILE = load_profile()
TARGET = "#/properties/inputs/properties/y/default"


def io_schema(x: Any, y: Any = True, **keywords: Any) -> dict[str, Any]:
    """Build an IO schema with two inputs.

    Args:
        x: Schema of the input ``x``.
        y: Schema of the input ``y``.
        **keywords: Other keywords of the root.

    Returns:
        The IO schema.
    """
    return {
        "$schema": PROFILE["$id"],
        "type": "object",
        "properties": {"inputs": {"type": "object", "properties": {"x": x, "y": y}}},
        **keywords,
    }


def error_of(schema: dict[str, Any]) -> ValidationError:
    """Validate a schema that doesn't comply.

    Args:
        schema: The IO schema.

    Returns:
        The error.
    """
    with pytest.raises(ValidationError) as caught:
        validate_schema(schema)
    return caught.value


@pytest.mark.parametrize("keyword", ["$ref", "$dynamicRef"])
@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ({"type": "bogus"}, "'bogus' is not valid"),
        ({"allOf": 5}, "5 is not of type 'array'"),
        ({"minLength": "x"}, "'x' is not of type 'integer'"),
        ({"properties": {"a": {"type": "bogus"}}}, "'bogus' is not valid"),
        # The rules of the profile hold too, as for every nested schema
        ({"x-ga4gh-unknown": 1}, "x-ga4gh-unknown"),
        ({"x-ga4gh-tabular-schema": {"type": "bogus"}}, "'bogus' is not valid"),
        (5, "5 is not of type 'object', 'boolean'"),
        ("text", "'text' is not of type 'object', 'boolean'"),
        (None, "None is not of type 'object', 'boolean'"),
        ([{}], "[{}] is not of type 'object', 'boolean'"),
    ],
)
def test_malformed_targets_are_errors_of_the_schema(
    keyword: str, target: Any, reason: str
) -> None:
    """Test references to content that the meta-schema doesn't check.

    Args:
        keyword: Keyword of the reference.
        target: What it points to, a default value.
        reason: What is wrong with it.
    """
    schema = io_schema({keyword: TARGET}, {"default": target})

    error = error_of(schema)

    assert error.message.startswith(
        f"'{keyword}' points to '{TARGET}', which isn't a valid schema: "
    )
    assert reason in error.message
    assert error.json_path == f"$.properties.inputs.properties.x['{keyword}']"


def test_the_error_says_where_in_the_target() -> None:
    """Test that the message locates the mistake below the target."""
    target = {"properties": {"a": {"type": "bogus"}}}
    error = error_of(io_schema({"$ref": TARGET}, {"default": target}))
    assert error.message.endswith("(at $.properties.a.type of the target)")


def test_run_requests_report_malformed_targets() -> None:
    """Test that values aren't checked against such a schema (issue #183)."""
    schema = io_schema({"$ref": TARGET}, {"default": {"type": "bogus"}})
    with pytest.raises(ValidationError, match="isn't a valid schema"):
        build_run_request(schema, {"x": "v"}, "main.nf", EngineBinding("NFL", "25.0"))


@pytest.mark.parametrize(
    "target", [True, False, {}, {"type": "string"}, {"$ref": TARGET}, {"$ref": "#"}]
)
def test_valid_targets_outside_defs_are_accepted(target: Any) -> None:
    """Test references to schemas in places that hold no schemas.

    Args:
        target: The schema.
    """
    validate_schema(io_schema({"$ref": TARGET}, {"default": target}))


@pytest.mark.parametrize(
    "reference",
    [
        # Unresolvable references are reported when values are checked
        "#/$defs/missing",
        "#missing",
        "https://example.org/missing.json",
        # Points to a schema that the meta-schema has checked
        "#/properties/inputs/properties/y",
        "#",
        # A map of schemas, which is a schema with unknown keywords
        "#/properties",
    ],
)
def test_other_references_are_accepted(reference: str) -> None:
    """Test that the check changes nothing for other references.

    Args:
        reference: The reference.
    """
    validate_schema(io_schema({"$ref": reference}))


@pytest.mark.parametrize(
    "reference",
    [
        "#/properties/inputs/type/name",
        "#/properties/inputs/properties/y/default/n/m",
        "#/properties/inputs/properties/y/default/list/name",
    ],
)
def test_references_through_values_are_errors(reference: str) -> None:
    """Test pointers into strings and numbers, and names of array items.

    Args:
        reference: The reference.
    """
    error = error_of(io_schema({"$ref": reference}, {"default": {"n": 1, "list": []}}))
    assert error.message == (
        f"'$ref' points to '{reference}', which can't be resolved in the schema."
    )


def test_targets_are_followed() -> None:
    """Test that the references of targets are checked, with their location."""
    schema = io_schema(
        {"$ref": TARGET},
        {"default": {"items": {"$ref": "#/properties/inputs/examples/0"}}},
    )
    schema["properties"]["inputs"]["examples"] = [{"type": "bogus"}]

    error = error_of(schema)

    assert "'#/properties/inputs/examples/0'" in error.message
    assert error.json_path == "$.properties.inputs.properties.y.default.items['$ref']"


def test_references_in_every_subschema_are_checked() -> None:
    """Test references in lists, maps and tabular schemas."""
    bad = {"$ref": TARGET}
    for holder in (
        {"allOf": [bad]},
        {"$defs": {"a": bad}},
        {"not": bad},
        {"dependencies": {"a": ["b"], "c": bad}},
        {
            "type": "string",
            "x-ga4gh-file": {"kind": "file", "mediaType": "text/csv"},
            "x-ga4gh-tabular-schema": {"items": bad},
        },
    ):
        validate_schema(io_schema(holder, {"default": {}}))
        error_of(io_schema(holder, {"default": 5}))


def test_base_uris_are_respected() -> None:
    """Test references in, and to, a resource embedded with ``$id``."""
    embedded = {
        "$id": "https://example.org/embedded",
        "default": {"type": "bogus"},
        "properties": {"a": {"$ref": "#/default"}},
    }
    error = error_of(io_schema(True, embedded, default={}))
    assert error.json_path == "$.properties.inputs.properties.y.properties.a['$ref']"

    del embedded["properties"]
    reference = {"$ref": "https://example.org/embedded#/default"}
    error_of(io_schema(reference, embedded))
    # The same pointer from the root, whose `$id` is another
    url = "https://example.org/v1/root.json"
    validate_schema(
        io_schema({"$ref": f"{url}#/default"}, embedded, default={}, **{"$id": url})
    )


def test_custom_meta_schemas_check_no_targets() -> None:
    """Test that only the profile says where the schemas of a document are."""
    schema = io_schema({"$ref": TARGET}, {"default": 5})
    validate_schema(schema, {"type": "object"})


def test_the_keywords_are_those_of_the_profile() -> None:
    """Test that the check visits what the meta-schema checks as a schema."""
    subschemas = PROFILE["$defs"]["node"]["$defs"]["subschemas"]["properties"]
    maps = {key for key, rule in subschemas.items() if "additionalProperties" in rule}
    lists = {key for key, rule in subschemas.items() if "items" in rule}
    assert maps == MAPS_OF_SCHEMAS
    assert lists == LISTS_OF_SCHEMAS
    assert subschemas.keys() - maps - lists == SINGLE_SCHEMAS


def test_the_base_uri_depends_on_the_way_to_a_target() -> None:
    """Test a reference that points elsewhere if its schema is reached directly.

    Through the first target, whose ``$id`` applies, ``#/default`` points to
    nothing; through the second, it points to the default of the root.
    """
    target = {"not": {"$id": "https://example.org/x", "$ref": "#/default"}}
    schema = io_schema(
        {"allOf": [{"$ref": TARGET}, {"$ref": f"{TARGET}/not"}]},
        {"default": target},
        default={"type": "bogus"},
    )
    assert "points to '#/default'" in error_of(schema).message


def test_the_id_of_a_target_applies_to_its_references() -> None:
    """Test a target that is a resource of its own."""
    target = {"$id": "https://example.org/v2/a", "$ref": "b#/default"}
    schema = io_schema({"$ref": TARGET}, {"default": target})
    schema["$defs"] = {
        "b": {"$id": "https://example.org/v2/b", "default": {"type": "bogus"}}
    }
    assert "points to 'b#/default'" in error_of(schema).message


def test_the_id_of_a_target_applies_once() -> None:
    """Test a relative ``$id`` that the lookup of the target has applied."""
    definitions = {
        "a": {"$id": "a/", "$ref": "b#/default"},
        "b": {"$id": "a/b", "default": {"type": "integer"}},
        "c": {"$id": "a/a/b", "default": {"type": "bogus"}},
    }
    root = "https://example.org/r/"
    schema = io_schema({"$ref": f"{root}a/"}, **{"$id": root, "$defs": definitions})
    validate_schema(schema)


@pytest.mark.parametrize(
    ("root", "nested"),
    [
        ({}, ""),
        ({}, "#"),
        ({"$id": "https://example.org/r"}, "https://example.org/r"),
        ({"$id": "https://example.org/r"}, "r"),
    ],
)
def test_nested_ids_cannot_replace_the_document(
    root: dict[str, str], nested: str
) -> None:
    """Test a nested schema that would take over the references of the root.

    Args:
        root: The ``$id`` of the document, if any.
        nested: The ``$id`` of the nested schema.
    """
    definitions = {"a": {"$id": nested}}
    schema = io_schema(
        {"$ref": TARGET},
        {"default": {"type": "bogus"}},
        **root,
        **{"$defs": definitions},
    )
    error = error_of(schema)
    assert "identifies the document itself" in error.message
    assert error.json_path == "$['$defs'].a"


@pytest.mark.parametrize("identifier", [5, "http://[", "a b"])
def test_malformed_ids_of_targets_are_errors(identifier: Any) -> None:
    """Test an ``$id`` that isn't a URI reference.

    Args:
        identifier: The ``$id``.
    """
    target = {"$id": identifier}
    message = error_of(io_schema({"$ref": TARGET}, {"default": target})).message
    assert "(at $['$id'] of the target)" in message


@pytest.mark.parametrize(
    "schema",
    [
        {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "dependencies": {"a": {}, "b": ["c"]},
        },
        {"$schema": "http://json-schema.org/draft-03/schema#", "extends": 5},
        {"$schema": "http://json-schema.org/draft-04/schema#", "id": 5},
    ],
)
def test_nested_schemas_of_older_drafts(schema: dict[str, Any]) -> None:
    """Test schemas in which ``referencing`` can't look for identifiers.

    Args:
        schema: The nested schema, valid against the profile.
    """
    validate_schema(io_schema(schema))
    validate_schema(io_schema(schema, {"$ref": "#/$defs/a"}, **{"$defs": {"a": {}}}))
    # Needs the identifiers of the document, as the check of values does
    error = error_of(io_schema(schema, {"$ref": "#a"}))
    assert "can't be resolved" in error.message


def test_each_target_is_checked_once() -> None:
    """Test that shared and mutual targets aren't checked again."""
    count = 50
    targets = [
        {"anyOf": [{"$ref": f"{TARGET}/{i % count}"} for i in range(n, n + 3)]}
        for n in range(count)
    ]
    schema = io_schema(
        {"allOf": [{"$ref": f"{TARGET}/{i % count}"} for i in range(3 * count)]},
        {"default": targets},
    )
    checked: list[Any] = []
    check_reference_targets(schema, checked.append)
    assert checked == targets


def test_nested_targets_are_checked_with_the_outermost() -> None:
    """Test that targets nested in each other aren't checked one by one.

    The time would grow with the depth times the size, for a schema that may
    come from anywhere.
    """
    target: dict[str, Any] = {}
    for _ in range(40):
        target = {"not": target}
    references = [{"$ref": TARGET + "/not" * depth} for depth in range(40, -1, -1)]
    schema = io_schema({"allOf": references}, {"default": target})
    checked: list[Any] = []
    check_reference_targets(schema, checked.append)
    assert checked == [target]
