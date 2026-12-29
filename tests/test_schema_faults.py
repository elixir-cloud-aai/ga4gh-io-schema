# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Tests of faults of an IO schema that show only when values are checked.

``validate_schema`` accepts these schemas, but jsonschema can't check a value
against them. The package and the host of the form report that as the error
that they have for such a schema, not as whatever jsonschema raises.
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
