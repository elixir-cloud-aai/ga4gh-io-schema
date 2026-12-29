# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Tests of faults of an IO schema that show only when values are checked.

``validate_schema`` accepts these schemas, but jsonschema can't check a value
against them. The package and the host of the form report that as the error
that they have for such a schema, not as whatever jsonschema raises. Values
that are hard to check against a valid schema are no such fault: they get an
ordinary error, or none.
"""

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import form_host
import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import UnknownType
from referencing.exceptions import Unresolvable

from ga4gh_io_schema.cli import main
from ga4gh_io_schema.outputs import NormalisationError, normalise_outputs
from ga4gh_io_schema.patterns import PatternError, schema_faults
from ga4gh_io_schema.validator import load_profile, validate_schema
from ga4gh_io_schema.wes import (
    TranslationError,
    WorkflowParamsError,
    build_run_request,
    error_response,
    from_workflow_params,
)

PROFILE = load_profile()["$id"]
DOCUMENT = "https://example.org/schemas/faults/1.0.0"
URL = "https://example.org/main.nf"
VALUE = 4711
DRAFT_3 = {"$schema": "http://json-schema.org/draft-03/schema#", "disallow": 5}
BOGUS = {"default": {"type": "bogus"}}
TO_BOGUS = "#/$defs/z/default"
FAULT = "The values can't be checked: a part of the schema isn't a valid schema ({})."


def io_schema(x: Any, **defs: Any) -> dict[str, Any]:
    """Build an IO schema with an input and an output, ``x``.

    Args:
        x: The schema of both.
        **defs: The ``$defs``.

    Returns:
        The IO schema, which ``validate_schema`` accepts.
    """
    schema = {
        "$schema": PROFILE,
        "$id": DOCUMENT,
        "x-ga4gh-workflow": {
            "descriptor_type": "NFL",
            "descriptor_type_version": "DSL2",
        },
        "type": "object",
        "properties": {
            "inputs": {"type": "object", "properties": {"x": x}},
            "outputs": {"type": "object", "properties": {"x": x}},
        },
        "$defs": defs,
    }
    validate_schema(copy.deepcopy(schema))
    return schema


OLDER_DRAFT = io_schema(DRAFT_3)
META_SCHEMA = io_schema({"$ref": f"{PROFILE}#/title"})
ID_UNDER_NOT = io_schema(
    {"not": {"$id": "https://example.org/other", "$ref": TO_BOGUS}}, z=BOGUS
)
DYNAMIC = io_schema(
    {"$ref": "https://example.org/outer"},
    outer={
        "$id": "https://example.org/outer",
        "$ref": "https://example.org/inner",
        "$defs": {
            "draft_3": {
                "$schema": DRAFT_3["$schema"],
                "extends": [
                    {
                        "$schema": Draft202012Validator.META_SCHEMA["$id"],
                        "$dynamicAnchor": "node",
                        "type": "bogus",
                    }
                ],
            }
        },
    },
    inner={
        "$id": "https://example.org/inner",
        "$dynamicRef": "#node",
        "$defs": {"node": {"$dynamicAnchor": "node", "type": "integer"}},
    },
)
# The first branch accepts the value, so only the translation, which looks for
# all branches that apply, gets to the second one
LATER_BRANCH = io_schema({"anyOf": [{"type": "integer"}, DRAFT_3]})
MALFORMED_NESTED = io_schema(True, z={"$schema": DRAFT_3["$schema"], "extends": 5})

INPUT_FAULTS = [
    pytest.param(OLDER_DRAFT, "TypeError", id="older-draft"),
    pytest.param(META_SCHEMA, "AttributeError", id="meta-schema"),
    pytest.param(ID_UNDER_NOT, "UnknownType", id="id-under-not"),
    pytest.param(DYNAMIC, "UnknownType", id="dynamic-ref"),
    pytest.param(LATER_BRANCH, "TypeError", id="later-branch"),
]


@pytest.mark.parametrize(("schema", "cause"), INPUT_FAULTS)
def test_run_requests(schema: dict[str, Any], cause: str) -> None:
    """Test that building a run request blames the schema.

    Args:
        schema: The IO schema.
        cause: Name of the exception that jsonschema raises.
    """
    with pytest.raises(TranslationError) as caught:
        build_run_request(schema, {"x": VALUE}, URL)
    assert caught.value.message == FAULT.format(cause)
    assert caught.value.path == ()
    assert type(caught.value.__cause__).__name__ == cause


@pytest.mark.parametrize(("schema", "cause"), INPUT_FAULTS)
def test_incoming_run_requests(schema: dict[str, Any], cause: str) -> None:
    """Test that a server gets an error that blames the schema, not the value.

    Args:
        schema: The IO schema.
        cause: Name of the exception that jsonschema raises.
    """
    with pytest.raises(WorkflowParamsError) as caught:
        from_workflow_params(schema, {"x": VALUE})
    assert error_response(caught.value) == {
        "msg": f"workflow_params: {FAULT.format(cause)}",
        "status_code": 400,
    }


@pytest.mark.parametrize(
    "pointer", ["/title/foo", "/allOf/x", "/type/foo"], ids=lambda p: p.strip("/")
)
@pytest.mark.parametrize("unused", [False, True], ids=["direct", "unused-else"])
def test_references_that_cant_be_followed(pointer: str, unused: bool) -> None:
    """Test references into the profile that no lookup can follow.

    A server looks up the references of every branch, also of those that no
    value uses, to collect the keys of the inputs.

    Args:
        pointer: Pointer through a string or to a name in an array.
        unused: Whether the reference is in a branch that never applies.
    """
    reference: dict[str, Any] = {"$ref": f"{PROFILE}#{pointer}"}
    schema = io_schema({"if": True, "else": reference} if unused else reference)
    with pytest.raises(WorkflowParamsError) as caught:
        from_workflow_params(schema, {"x": VALUE})
    assert caught.value.message == FAULT.format("ValueError")
    assert caught.value.path == ()
    if unused:
        assert build_run_request(schema, {"x": VALUE}, URL)
    else:
        with pytest.raises(TranslationError) as built:
            build_run_request(schema, {"x": VALUE}, URL)
        assert built.value.message == FAULT.format("ValueError")


@pytest.mark.parametrize(
    ("schema", "cause"),
    [
        pytest.param(OLDER_DRAFT, "TypeError", id="older-draft"),
        pytest.param(ID_UNDER_NOT, "UnknownType", id="id-under-not"),
        pytest.param(DYNAMIC, "UnknownType", id="dynamic-ref"),
        # Fails while the schema is searched for nested schemas with an `$id`
        pytest.param(MALFORMED_NESTED, "TypeError", id="malformed-nested"),
    ],
)
@pytest.mark.parametrize("state", ["COMPLETE", "EXECUTOR_ERROR"])
def test_outputs(schema: dict[str, Any], cause: str, state: str) -> None:
    """Test that normalising outputs blames the schema.

    Args:
        schema: The IO schema.
        cause: Name of the exception that jsonschema raises.
        state: State of the run.
    """
    with pytest.raises(NormalisationError) as caught:
        normalise_outputs(schema, {"state": state, "outputs": {"x": VALUE}})
    assert str(caught.value) == FAULT.format(cause)
    assert type(caught.value.__cause__).__name__ == cause


@pytest.mark.parametrize(
    ("schema", "cause"),
    # The host doesn't have the meta-schemas at hand when it checks values,
    # so it can't resolve the reference into them
    [param for param in INPUT_FAULTS if param.id != "meta-schema"],
)
def test_host(schema: dict[str, Any], cause: str) -> None:
    """Test that the host of the form answers with an error of the request.

    Args:
        schema: The IO schema.
        cause: Name of the exception that jsonschema raises.
    """
    request, _, errors = form_host.build_request(schema, {"x": VALUE}, url=URL)
    assert request is None
    assert errors == [{"pointer": "", "message": FAULT.format(cause)}]


@pytest.mark.parametrize(
    ("command", "option", "document"),
    [
        pytest.param("wes-params", "--values", {"x": VALUE}, id="wes-params"),
        pytest.param("wes-validate", "--params", {"x": VALUE}, id="wes-validate"),
        pytest.param(
            "outputs",
            "--run-log",
            {"state": "COMPLETE", "outputs": {"x": VALUE}},
            id="outputs",
        ),
    ],
)
def test_commands(
    command: str,
    option: str,
    document: dict[str, Any],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Test that the commands exit with status 1 and blame the schema.

    Args:
        command: Name of the command.
        option: Its option for the document to check.
        document: The document.
        tmp_path: Pytest fixture providing a temporary directory.
        capsys: Pytest fixture capturing standard output and error.
    """
    schema_file, document_file = tmp_path / "schema.json", tmp_path / "document.json"
    schema_file.write_text(json.dumps(OLDER_DRAFT), encoding="utf-8")
    document_file.write_text(json.dumps(document), encoding="utf-8")
    status = main([command, "--schema", str(schema_file), option, str(document_file)])
    assert status == 1
    assert FAULT.format("TypeError") in capsys.readouterr().err


LONE_SURROGATE = "\ud800"
HUGE = 10**400


def assert_checked(x: dict[str, Any], value: Any, valid: bool) -> None:
    """Assert that every entry point checks a value, and with what result.

    Args:
        x: The schema of the input and the output.
        value: The value.
        valid: Whether the value is valid; if not, each entry point has to
            give an error located at the value.
    """
    schema = io_schema(x)
    errors = form_host.build_request(schema, {"x": value}, url=URL)[2]
    run_log = {"state": "COMPLETE", "outputs": {"x": value}}
    normalised = normalise_outputs(schema, run_log)
    if valid:
        assert build_run_request(schema, {"x": value}, URL)
        assert from_workflow_params(schema, {"x": value}) == {"x": value}
        assert (errors, normalised.errors) == ([], [])
        return
    with pytest.raises(TranslationError) as built:
        build_run_request(schema, {"x": value}, URL)
    with pytest.raises(WorkflowParamsError) as received:
        from_workflow_params(schema, {"x": value})
    assert (built.value.path, received.value.path) == (("x",), ("x",))
    assert {error["pointer"] for error in errors} == {"/x"}
    assert {error.location for error in normalised.errors} == {"$.x"}
    messages = [
        built.value.message,
        received.value.message,
        *(error["message"] for error in errors),
        *(error.message for error in normalised.errors),
    ]
    assert not [message for message in messages if "can't be checked" in message]


@pytest.mark.parametrize(
    ("x", "value", "valid"),
    [
        pytest.param({"pattern": "^a"}, LONE_SURROGATE, False, id="pattern"),
        # Whatever the schema does with the pattern, or without one
        pytest.param(
            {"not": {"pattern": r"[\ud800-\udfff]"}}, LONE_SURROGATE, False, id="not"
        ),
        pytest.param(
            {"pattern": r"^[\u0000-\uD7FF\uE000-\uFFFF]*$"},
            LONE_SURROGATE,
            False,
            id="pattern-without-surrogates",
        ),
        pytest.param({"type": "string"}, LONE_SURROGATE, False, id="no-pattern"),
        pytest.param({"format": "regex"}, LONE_SURROGATE, False, id="regex"),
        pytest.param({"format": "relative-json-pointer"}, "\u00b21", False, id="int"),
        pytest.param({"pattern": "^.$"}, "\U0001f600", True, id="surrogate-pair"),
        pytest.param({"format": "regex"}, "a{99999999999}", True, id="regex-count"),
        pytest.param(
            {"patternProperties": {r"[\ud800-\udfff]": False}},
            {LONE_SURROGATE: 1},
            False,
            id="key",
        ),
        pytest.param({"multipleOf": 0.1}, HUGE, True, id="huge-multiple"),
        pytest.param({"multipleOf": 0.3}, HUGE, False, id="huge-no-multiple"),
        pytest.param({"multipleOf": HUGE}, 0.5, False, id="huge-divisor"),
        pytest.param({"multipleOf": 0.5}, float("nan"), False, id="nan"),
        pytest.param({"multipleOf": 0.5}, float("inf"), False, id="infinity"),
        pytest.param({"multipleOf": 2}, float("-inf"), False, id="minus-infinity"),
    ],
)
def test_values_that_are_hard_to_check(
    x: dict[str, Any], value: Any, valid: bool
) -> None:
    """Test that a value never makes a valid schema look broken.

    Args:
        x: A valid schema.
        value: A value on which jsonschema or the engine of regular
            expressions raises.
        valid: Whether the value is valid.
    """
    assert_checked(x, value, valid)


def test_other_outputs_are_kept() -> None:
    """Test that an odd output is removed alone if the run didn't complete."""
    schema = io_schema({"type": "string", "pattern": "^a"})
    schema["properties"]["outputs"]["properties"]["y"] = {"type": "integer"}
    outputs = {"x": LONE_SURROGATE, "y": 1}
    result = normalise_outputs(schema, {"state": "CANCELED", "outputs": outputs})
    assert result.outputs == {"y": 1}
    assert result.removed == {"x": LONE_SURROGATE}


@pytest.mark.parametrize(
    "cell",
    [
        pytest.param(DRAFT_3, id="cell"),
        pytest.param({"anyOf": [{"type": "string"}, DRAFT_3]}, id="later-branch"),
    ],
)
def test_sample_sheets_of_the_host(cell: dict[str, Any]) -> None:
    """Test that the host answers likewise for the rows of a sample sheet.

    Args:
        cell: The schema of the cells of the only column.
    """
    row = {"type": "object", "properties": {"sample": {"type": "string", **cell}}}
    schema = io_schema(
        {
            "type": "string",
            "x-ga4gh-file": {"kind": "file", "mediaType": "text/csv"},
            "x-ga4gh-tabular-schema": {"type": "array", "items": row},
        }
    )
    values = {"x": [{"sample": "S1"}]}
    request, attachments, errors = form_host.build_request(schema, values, url=URL)
    assert (request, attachments) == (None, [])
    assert errors == [{"pointer": "", "message": FAULT.format("TypeError")}]


def test_engine_names_that_arent_unicode(tmp_path: Path) -> None:
    """Test a name from the schema that no request can carry as UTF-8.

    Args:
        tmp_path: Pytest fixture providing a temporary directory.
    """
    name = f"p{LONE_SURROGATE}"
    schema = io_schema({"type": "integer", "x-ga4gh-parameter": {"name": name}})
    with pytest.raises(TranslationError, match="valid Unicode") as caught:
        build_run_request(schema, {"x": 1}, URL)
    assert caught.value.path == ("x",)
    errors = form_host.build_request(schema, {"x": 1}, url=URL)[2]
    assert errors == [{"pointer": "/x", "message": "The text isn't valid Unicode."}]

    paths = [tmp_path / file for file in ("schema.json", "values.json", "out.json")]
    for path, text in zip(
        paths, (json.dumps(schema), '{"x": 1}', "before"), strict=True
    ):
        path.write_text(text, encoding="utf-8")
    schema_file, values_file, output = map(str, paths)
    command = ["wes-params", "--schema", schema_file, "--values", values_file]
    assert main([*command, "--output", output]) == 1
    assert paths[2].read_text(encoding="utf-8") == "before"


@pytest.mark.parametrize("state", ["COMPLETE", "EXECUTOR_ERROR"])
def test_output_names_that_arent_unicode(state: str) -> None:
    """Test that such an output is reported by its name, and others are kept.

    Args:
        state: State of the run.
    """
    name = f"x{LONE_SURROGATE}"
    schema = io_schema(True)
    schema["properties"]["outputs"]["properties"][name] = {"type": "string"}
    outputs = {name: "a", "x": 1}
    result = normalise_outputs(schema, {"state": state, "outputs": outputs})
    assert [(error.output, error.message) for error in result.errors] == [
        (name, "The text isn't valid Unicode.")
    ]
    if state == "COMPLETE":
        assert (result.outputs, result.removed) == (outputs, {})
    else:
        assert (result.outputs, result.removed) == ({"x": 1}, {name: "a"})


@pytest.mark.parametrize("state", ["COMPLETE", "EXECUTOR_ERROR"])
def test_names_that_differ_in_a_lone_surrogate(state: str) -> None:
    """Test that an odd name doesn't hide the value of a similar one.

    Args:
        state: State of the run.
    """
    odd, other = f"a{LONE_SURROGATE}", "a\ufffd"
    schema = io_schema(True)
    schema["properties"]["outputs"]["properties"] = {
        other: {"type": "integer"},
        odd: {},
    }
    outputs = {other: "no integer", odd: 5}
    result = normalise_outputs(schema, {"state": state, "outputs": outputs})
    assert {error.output for error in result.errors} == {odd, other}


@pytest.mark.parametrize("state", ["COMPLETE", "EXECUTOR_ERROR"])
def test_odd_outputs_are_reported_alone(state: str) -> None:
    """Test that text that isn't valid Unicode leads to no other error.

    Neither the check of the outputs without the odd ones, nor a fault in the
    schema of an odd one.

    Args:
        state: State of the run.
    """
    odd, other = f"a{LONE_SURROGATE}", "a\ufffd"
    schema = io_schema({"type": "string", "maxLength": 1})
    schema["properties"]["outputs"] = {
        "type": "object",
        "properties": {
            odd: {"type": "string"},
            other: {"type": "integer"},
            "faulty": DRAFT_3,
        },
        "required": [odd, "faulty"],
    }
    outputs = {
        other: "no integer",
        odd: LONE_SURROGATE,
        "faulty": {"y": [LONE_SURROGATE]},
    }
    result = normalise_outputs(schema, {"state": state, "outputs": outputs})
    assert sorted((str(e.output), e.location, e.message) for e in result.errors) == [
        (odd, f"$['{odd}']", "The text isn't valid Unicode."),
        (other, f"$['{other}']", "'no integer' is not of type 'integer'"),
        ("faulty", "$.faulty.y[0]", "The text isn't valid Unicode."),
    ]
    if state != "COMPLETE":
        assert (result.outputs, result.removed) == ({}, outputs)


def test_host_reports_odd_text_alone() -> None:
    """Test that no fault of the schema hides the location of such text."""
    row = {"type": "object", "properties": {"sample": {"type": "string", **DRAFT_3}}}
    schema = io_schema({"type": "string", "pattern": "^a"})
    schema["properties"]["inputs"]["properties"] |= {
        "faulty": DRAFT_3,
        "sheet": {
            "type": "string",
            "x-ga4gh-file": {"kind": "file", "mediaType": "text/csv"},
            "x-ga4gh-tabular-schema": {"type": "array", "items": row},
        },
    }
    values = {
        "x": LONE_SURROGATE,
        "faulty": 1,
        "sheet": [{"sample": "S1"}, {"sample": LONE_SURROGATE}],
    }
    expected = [
        {"pointer": pointer, "message": "The text isn't valid Unicode."}
        for pointer in ("/x", "/sheet/1/sample")
    ]
    assert form_host.build_request(schema, values, url=URL) == (None, [], expected)
    assert form_host.validation_errors(schema, values) == expected


def test_deeply_nested_values_that_the_schema_ignores() -> None:
    """Test that a value that no keyword descends into is no problem."""
    deep: list[Any] = []
    for _ in range(5_000):
        deep = [deep]
    schema = io_schema(True)
    assert form_host.validation_errors(schema, {"x": deep}) == []
    run_log = {"state": "COMPLETE", "outputs": {"x": deep}}
    assert normalise_outputs(schema, run_log).errors == []
    run_log["outputs"] = {"x": [LONE_SURROGATE, deep]}
    located = [error.location for error in normalise_outputs(schema, run_log).errors]
    assert located == ["$.x[0]"]


def test_odd_text_is_located_once_for_each_output() -> None:
    """Test that the number of locations grows with the outputs only."""
    names = [f"y{index}" for index in range(10)]
    schema = io_schema(DRAFT_3)
    properties = schema["properties"]["outputs"]["properties"]
    properties |= {name: {"type": "array"} for name in names}
    outputs: dict[str, Any] = {name: [1, *[LONE_SURROGATE] * 5] for name in names}
    result = normalise_outputs(schema, {"state": "CANCELED", "outputs": outputs})
    assert [error.location for error in result.errors] == [f"$.{n}[1]" for n in names]
    assert result.removed == outputs

    # An error for the schema names a few of them
    run_log = {"state": "COMPLETE", "outputs": {"x": 1, **outputs}}
    with pytest.raises(NormalisationError) as caught:
        normalise_outputs(schema, run_log)
    assert str(caught.value).endswith(" Unicode: $.y0[1], $.y1[1], $.y2[1], …")


def test_a_fault_of_another_output_names_odd_text() -> None:
    """Test that the error for the schema also has the location of such text."""
    schema = io_schema(DRAFT_3)
    schema["properties"]["outputs"]["properties"]["y"] = True
    outputs = {"x": 1, "y": LONE_SURROGATE}
    with pytest.raises(NormalisationError) as caught:
        normalise_outputs(schema, {"state": "COMPLETE", "outputs": outputs})
    assert str(caught.value) == (
        f"{FAULT.format('TypeError')} Text that isn't valid Unicode: $.y"
    )
    assert isinstance(caught.value.__cause__, TypeError)


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (f"a{LONE_SURROGATE}", "text that isn't valid Unicode"),
        (f"file:///wd/{LONE_SURROGATE}", "text that isn't valid Unicode"),
        (f"/wd{LONE_SURROGATE}/a", "text that isn't valid Unicode"),
        ("file://[a", "a malformed URI"),
        ("file://\u2100/x", "a malformed URI"),
    ],
)
def test_files_that_cant_be_uris(value: str, reason: str) -> None:
    """Test that a path or URI that can't be converted is reported alone.

    Args:
        value: The reported value.
        reason: Why it can't be converted.
    """
    schema = io_schema({"type": "string", "x-ga4gh-file": {"kind": "file"}})
    result = normalise_outputs(
        schema,
        {"state": "COMPLETE", "outputs": {"x": value}},
        output_dir="s3://b/o",
        local_dir=f"/wd{LONE_SURROGATE}" if value.startswith("/wd") else "/wd",
        files=[f"a{LONE_SURROGATE}", "b"],
    )
    assert [item.reason for item in result.unconverted] == [reason]
    assert [item.reason for item in result.skipped_files] == [
        "text that isn't valid Unicode"
    ]
    assert result.unmatched_files == ["s3://b/o/b"]


def test_text_of_sample_sheets_that_isnt_unicode() -> None:
    """Test that the host locates such a cell, also under a pattern."""
    cell = {"type": "string", "pattern": "^a"}
    row = {"type": "object", "properties": {"sample": cell}}
    schema = io_schema(
        {
            "type": "string",
            "x-ga4gh-file": {"kind": "file", "mediaType": "text/csv"},
            "x-ga4gh-tabular-schema": {"type": "array", "items": row},
        }
    )
    values = {"x": [{"sample": f"a{LONE_SURROGATE}"}]}
    errors = form_host.build_request(schema, values, url=URL)[2]
    assert errors == [
        {"pointer": "/x/0/sample", "message": "The text isn't valid Unicode."}
    ]


def test_errors_that_callers_get_already() -> None:
    """Test that faults with an error of their own keep it.

    The values of a ``default`` that a reference points to may hold a nested
    schema with the ``$id`` of the document, whose references then lead into
    the document.
    """
    nested = {"$id": DOCUMENT, "$defs": {"q": True}, "$ref": "#/$defs/q"}
    schema = io_schema({"$ref": "#/$defs/y/default"}, y={"default": {"not": nested}})
    with pytest.raises(TranslationError, match="can't be resolved locally"):
        build_run_request(schema, {"x": VALUE}, URL)
    log = {"state": "COMPLETE", "outputs": {"x": VALUE}}
    for unresolved in (schema, META_SCHEMA):
        with pytest.raises(NormalisationError, match="can't be resolved locally"):
            normalise_outputs(unresolved, log)
        errors = form_host.build_request(unresolved, {"x": VALUE}, url=URL)[2]
        assert [error["pointer"] for error in errors] == [""]
        assert "which can't be resolved" in errors[0]["message"]


@pytest.mark.parametrize(
    "error",
    [
        lambda: RecursionError("deep"),
        lambda: Unresolvable(ref="#/x"),
        lambda: PatternError("pattern"),
        lambda: TranslationError("own", ("x",)),
        lambda: KeyboardInterrupt(),
    ],
)
def test_other_exceptions_pass(error: Callable[[], BaseException]) -> None:
    """Test that exceptions that callers know pass through unchanged.

    Args:
        error: Makes the exception.
    """
    raised = error()
    with pytest.raises(type(raised)) as caught, schema_faults(TranslationError):
        raise raised
    assert caught.value is raised


def test_the_message_never_has_the_value() -> None:
    """Test that the text of the exception, which may quote it, is left out."""
    with pytest.raises(TranslationError) as caught, schema_faults(TranslationError):
        raise UnknownType("bogus", "secret", {"type": "bogus"})
    assert "secret" not in caught.value.message
