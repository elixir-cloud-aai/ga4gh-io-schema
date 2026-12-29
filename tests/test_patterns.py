# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for the ECMA-262 patterns of :mod:`ga4gh_io_schema.patterns`."""

import tracemalloc
from collections.abc import Callable
from typing import Any

import jsonschema
import pytest

from ga4gh_io_schema.patterns import (
    PatternError,
    ValuesValidator,
    find_lone_surrogates,
    is_pattern,
    search,
)
from ga4gh_io_schema.wes import _non_json, _placeholder


def errors(schema: dict[str, Any], instance: Any) -> list[str]:
    """Validate an instance against a schema.

    Args:
        schema: The schema.
        instance: The instance.

    Returns:
        The messages of the errors.
    """
    return [error.message for error in ValuesValidator(schema).iter_errors(instance)]


def test_dollar_doesnt_match_before_a_trailing_newline() -> None:
    """Test that ``$`` matches only at the end, as in ECMA-262."""
    assert not search("^[a-z]+$", "abc\n")
    assert search("^[a-z]+$", "abc")


def test_unicode_property_escapes() -> None:
    r"""Test that ``\p{...}``, which Python's ``re`` can't parse, works."""
    assert search(r"^\p{L}+$", "äbc")
    assert not search(r"^\p{L}+$", "a1")


def test_invalid_patterns_raise() -> None:
    """Test that an invalid pattern raises :class:`PatternError`."""
    with pytest.raises(PatternError, match="isn't a valid ECMA-262"):
        search("(", "a")


def test_pattern_keyword() -> None:
    """Test ``pattern``: strings are matched, other types ignored."""
    schema = {"pattern": "^[a-z]+$"}

    assert errors(schema, "abc") == []
    assert errors(schema, 1) == []
    assert errors(schema, "abc\n") == ["'abc\\n' does not match '^[a-z]+$'"]


def test_pattern_properties_keyword() -> None:
    """Test ``patternProperties``: members whose names match are validated."""
    schema = {"patternProperties": {r"^\p{L}+$": {"type": "integer"}}}

    assert errors(schema, {"ä": 1, "1": "x"}) == []
    assert errors(schema, {"ä": "x"}) == ["'x' is not of type 'integer'"]
    assert errors(schema, ["ä"]) == []


@pytest.mark.parametrize(
    ("schema", "instance", "expected"),
    [
        ({"additionalProperties": False}, {"a": 1}, ["was unexpected"]),
        ({"additionalProperties": False}, {"a": 1, "b": 2}, ["were unexpected"]),
        (
            {"patternProperties": {"^x$": {}}, "additionalProperties": False},
            {"x\n": 1},
            ["'x\\n' does not match any of the regexes: '^x$'"],
        ),
        (
            {"patternProperties": {"^x$": {}}, "additionalProperties": False},
            {"x\n": 1, "y": 2},
            ["'x\\n', 'y' do not match any of the regexes: '^x$'"],
        ),
        (
            {"properties": {"a": {}}, "additionalProperties": {"type": "integer"}},
            {"a": "x", "b": "y"},
            ["'y' is not of type 'integer'"],
        ),
        ({"additionalProperties": False}, ["a"], []),
        ({"additionalProperties": True}, {"a": 1}, []),
    ],
)
def test_additional_properties_keyword(
    schema: dict[str, Any], instance: Any, expected: list[str]
) -> None:
    """Test ``additionalProperties`` with ECMA-262 matching of names.

    Args:
        schema: The schema.
        instance: The instance.
        expected: Substrings of the expected messages, in order.
    """
    messages = errors(schema, instance)

    assert len(messages) == len(expected)
    for message, part in zip(messages, expected, strict=True):
        assert part in message


#: Schemas and instances on which :data:`ValuesValidator` must give the same
#: errors as jsonschema's validator: ASCII patterns, no trailing newlines.
SAME_AS_JSONSCHEMA: list[tuple[Any, Any]] = [
    ({"pattern": "^[a-z]+$"}, "Abc"),
    ({"multipleOf": 0.1}, 0.35),
    ({"multipleOf": 0.5}, 10**20),
    ({"multipleOf": 2}, 3),
    ({"multipleOf": 2}, "3"),
    ({"additionalProperties": False}, {"a": 1}),
    ({"additionalProperties": False}, {"a": 1, "b": 2}),
    ({"patternProperties": {"^x": {}}, "additionalProperties": False}, {"y": 1}),
    (
        {"patternProperties": {"^x": {}}, "additionalProperties": False},
        {"y": 1, "z": 2},
    ),
    ({"additionalProperties": {"type": "integer"}}, {"a": "x"}),
    ({"unevaluatedProperties": False}, {"a": 1, "b": 2}),
    ({"unevaluatedProperties": False}, {"a": 1}),
    ({"unevaluatedProperties": {"type": "integer"}}, {"a": "x", "b": 1}),
    ({"unevaluatedProperties": {"type": "integer"}}, {"a": "x", "b": "y"}),
    ({"unevaluatedProperties": False}, ["a"]),
    (
        {
            "properties": {"a": {}},
            "patternProperties": {"^b": {}},
            "unevaluatedProperties": False,
        },
        {"a": 1, "b1": 2, "c": 3},
    ),
    (
        {"additionalProperties": {"type": "integer"}, "unevaluatedProperties": False},
        {"a": 1, "b": "x"},
    ),
    (
        {"allOf": [{"properties": {"a": {}}}], "unevaluatedProperties": False},
        {"a": 1, "b": 2},
    ),
    (
        {
            "anyOf": [
                {"properties": {"a": {"type": "string"}}},
                {"patternProperties": {"^b": {}}},
            ],
            "unevaluatedProperties": False,
        },
        {"a": 1, "b": 2, "c": 3},
    ),
    (
        {
            "oneOf": [{"properties": {"a": {}}, "required": ["a"]}],
            "unevaluatedProperties": False,
        },
        {"a": 1, "c": 3},
    ),
    (
        {
            "dependentSchemas": {
                "a": {"properties": {"b": {}}},
                "x": {"properties": {"y": {}}},
            },
            "unevaluatedProperties": False,
        },
        {"a": 1, "b": 2, "y": 3},
    ),
    (
        {
            "if": {"properties": {"a": {"const": 1}}, "required": ["a"]},
            "then": {"properties": {"b": {}}},
            "else": {"properties": {"c": {}}},
            "unevaluatedProperties": False,
        },
        {"a": 1, "b": 2, "c": 3},
    ),
    (
        {
            "if": {"properties": {"a": {"const": 1}}, "required": ["a"]},
            "then": {"properties": {"b": {}}},
            "else": {"properties": {"c": {}}},
            "unevaluatedProperties": False,
        },
        {"a": 2, "b": 2, "c": 3},
    ),
    (
        {"if": {"required": ["a"]}, "unevaluatedProperties": False},
        {"a": 1},
    ),
    (
        {
            "$defs": {"d": {"properties": {"a": {}}}},
            "$ref": "#/$defs/d",
            "unevaluatedProperties": False,
        },
        {"a": 1, "b": 2},
    ),
    ({"allOf": [True], "unevaluatedProperties": False}, {"a": 1}),
]


@pytest.mark.parametrize(("schema", "instance"), SAME_AS_JSONSCHEMA)
def test_messages_are_those_of_jsonschema(schema: Any, instance: Any) -> None:
    """Test that the keywords give the errors of jsonschema's own keywords.

    Args:
        schema: The schema.
        instance: The instance.
    """
    expected = sorted(
        error.message
        for error in jsonschema.Draft202012Validator(schema).iter_errors(instance)
    )

    assert sorted(errors(schema, instance)) == expected


def test_unevaluated_properties_match_names_as_ecma_262() -> None:
    """Test that a name with a trailing newline is unevaluated."""
    schema = {"patternProperties": {"^[a-z]+$": {}}, "unevaluatedProperties": False}

    assert errors(schema, {"abc": 1}) == []
    assert errors(schema, {"abc\n": 1}) == [
        "Unevaluated properties are not allowed ('abc\\n' was unexpected)"
    ]


def test_is_pattern() -> None:
    r"""Test the ``regex`` format: ECMA-262 in Unicode mode, strings only."""
    assert is_pattern(r"^\p{L}+$")
    assert is_pattern(1)
    assert not is_pattern("(")
    assert not is_pattern(r"^a\-b$")
    assert not is_pattern("\ud800")


@pytest.mark.parametrize("huge", [1e308, 10**308, 10**309, 10**400])
def test_multiples_of_any_magnitude(huge: float) -> None:
    """Test numbers whose quotient is too large for a float.

    Args:
        huge: A multiple of 0.1, but not of 0.3.
    """
    assert errors({"multipleOf": 0.1}, huge) == []
    assert errors({"multipleOf": 0.3}, huge) == [f"{huge!r} is not a multiple of 0.3"]


@pytest.mark.parametrize(
    ("divisor", "number", "multiple"),
    [
        (0.1, 0.3, True),
        (0.01, 4.35, True),
        (0.1, 0.35, False),
        (0.1, 0.1 + 0.2, False),
        (1e308, 5e-324, False),
        (5e-324, 1e308, True),
        (2, 3.0, False),
        (2, 4.0, True),
        # `1e400` in the schema
        (float("inf"), 3, False),
        (float("inf"), 0, True),
        (0.5, True, True),
    ],
)
def test_multiples_are_exact(divisor: float, number: float, multiple: bool) -> None:
    """Test that numbers are divided as they are written, not as floats.

    Args:
        divisor: The value of ``multipleOf``.
        number: The number.
        multiple: Whether it is valid (as ``true`` is, which is no number).
    """
    assert (errors({"multipleOf": divisor}, number) == []) is multiple


def test_find_lone_surrogates() -> None:
    """Test that strings and keys are found, in order, but not valid text."""
    value = {
        "a": ["\ud800", "\U0001f600", 1],
        "b": {"x\udfff": "\ud83d"},
        "c": "\udc00",
    }
    assert find_lone_surrogates(value) == [("a", 0), ("b",), ("c",)]
    assert find_lone_surrogates("\ud800") == [()]


def test_find_lone_surrogates_at_any_depth() -> None:
    """Test values nested too deeply for a recursion, and cycles."""
    deep: list[Any] = ["\ud800"]
    for _ in range(5_000):
        deep = [deep]
    assert find_lone_surrogates(deep) == [(0,) * 5_001]
    cycle: list[Any] = ["\ud800"]
    cycle.append(cycle)
    assert find_lone_surrogates(cycle) == [(0,)]


@pytest.mark.parametrize(
    "search_value", [find_lone_surrogates, _non_json, _placeholder]
)
def test_wide_and_deep_values_need_little_memory(
    search_value: Callable[[Any], object],
) -> None:
    """Test that the memory doesn't grow with the depth times the width.

    With a location for each of the items, this value took more than 300 MB.

    Args:
        search_value: Searches a value without recursion.
    """
    value: list[Any] = [1] * 20_000
    for _ in range(2_000):
        value = [value]
    tracemalloc.start()
    try:
        assert not search_value(value)
        assert tracemalloc.get_traced_memory()[1] < 30_000_000
    finally:
        tracemalloc.stop()


def test_find_lone_surrogates_is_limited() -> None:
    """Test that the number of locations is limited."""
    assert find_lone_surrogates(["\ud800"] * 1_000) == [(i,) for i in range(100)]
