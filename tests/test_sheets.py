# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Tests of the sample sheets of the form proof of concept.

They cover the way from the rows of the grid to the run request: writing
the file by the rules of "Writing tabular files" in
``docs/specification/keywords.md`` (``prototype/host/sheets.py``), checking
the rows against ``x-ga4gh-tabular-schema``, and attaching the file to the
request (``prototype/host/form_host.py``).
"""

import copy
import csv
import io
import json
import time
from pathlib import Path
from typing import Any

import form_host
import pytest
import sheets
from jsonschema.exceptions import ValidationError
from test_form_host import FakeWes, _request, serve, wes  # noqa: F401

WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "workflows"
    / "samplesheet-nextflow"
)
SCHEMA = json.loads((WORKFLOW / "ga4gh-io.schema.json").read_text("utf-8"))
CSV = "text/csv"
TSV = "text/tab-separated-values"
ROW = {
    "sample": "S1",
    "fastq_1": "https://data.example.org/S1_1.fastq.gz",
    "strandedness": "auto",
}
ALLOWED = ("https", "s3")


def example_rows() -> list[dict[str, str]]:
    """Read the rows of the checked-in sheet, empty cells as absent members.

    Returns:
        The rows.
    """
    text = (WORKFLOW / "samplesheet.csv").read_bytes().decode("utf-8")
    return [
        {name: cell for name, cell in row.items() if cell}
        for row in csv.DictReader(io.StringIO(text, newline=""))
    ]


def sheet_schema(
    columns: dict[str, Any],
    *,
    annotation: dict[str, Any] | None = None,
    items: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build an IO schema with one input, ``sheet``, a sample sheet.

    Args:
        columns: The ``properties`` of the rows.
        annotation: Further members of ``x-ga4gh-file`` of the sheet.
        items: Further keywords of the schema of the rows.
        **extra: Further members of the IO schema, e.g., ``$defs`` (as
            ``defs``).

    Returns:
        The schema.
    """
    schema: dict[str, Any] = copy.deepcopy(SCHEMA)
    schema["properties"]["inputs"]["properties"] = {
        "sheet": {
            "type": "string",
            "x-ga4gh-file": {"kind": "file", "mediaType": CSV, **(annotation or {})},
            "x-ga4gh-tabular-schema": {
                "type": "array",
                "items": {"type": "object", "properties": columns, **(items or {})},
            },
        }
    }
    schema["properties"]["inputs"]["required"] = ["sheet"]
    if "defs" in extra:
        schema["$defs"] = extra["defs"]
    return schema


def build(
    schema: dict[str, Any], values: Any
) -> tuple[Any, list[sheets.Attachment], list[dict[str, str]]]:
    """Build the run request for values, as the host does.

    Args:
        schema: IO schema.
        values: Input values, with rows for sample sheets.

    Returns:
        The request, the attachments and the errors.
    """
    return form_host.build_request(schema, values, ALLOWED, "main.nf")


# Writing


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0.0, "0"),
        (-0.0, "0"),
        (2.0, "2"),
        (0.5, "0.5"),
        (-1234.5, "-1234.5"),
        (100.0, "100"),
        (1e16, "10000000000000000"),
        (1e20, "100000000000000000000"),
        (1e21, "1e+21"),
        (1.5e300, "1.5e+300"),
        (1e-6, "0.000001"),
        (-0.000001, "-0.000001"),
        (1e-7, "1e-7"),
        (1.25e-7, "1.25e-7"),
        (5e-324, "5e-324"),
        (333333333.33333329, "333333333.3333333"),
    ],
)
def test_numbers_are_written_as_ecmascript_does(value: float, text: str) -> None:
    """Test the serialisation of RFC 8785, Section 3.2.2.3."""
    assert sheets.number_text(value) == text


@pytest.mark.parametrize(
    ("value", "column", "text"),
    [
        ("a b", {"type": "string"}, "a b"),
        (" =1+1", {"type": "string"}, " =1+1"),
        (None, {"type": ["string", "null"]}, ""),
        (True, {"type": "boolean"}, "true"),
        (False, {}, "false"),
        (-12, {"type": "integer"}, "-12"),
        (2.0, {"type": "integer"}, "2"),
        (1e21, {"type": "integer"}, "1000000000000000000000"),
        (12345678901234567890, {"type": ["integer", "null"]}, "12345678901234567890"),
        (10**21, {"type": "number"}, "1e+21"),
        (2, {}, "2"),
    ],
)
def test_cells_follow_the_type(value: Any, column: Any, text: str) -> None:
    """Test the text of a cell for each kind of value."""
    assert sheets.cell_text(value, column, CSV) == text


@pytest.mark.parametrize(
    ("value", "media_type", "message"),
    [
        ([1], CSV, "one value"),
        ({}, CSV, "one value"),
        (float("inf"), CSV, "finite"),
        (float("nan"), CSV, "finite"),
        (10**400, CSV, "finite"),
        ("a\tb", CSV, "control characters"),
        ("a\0", CSV, "control characters"),
        ("a\x7f", CSV, "control characters"),
        ("a\tb", TSV, "tabs or line breaks"),
        ("a\nb", TSV, "tabs or line breaks"),
        ("\ud800", CSV, "Unicode"),
    ],
)
def test_cells_that_no_file_can_hold(value: Any, media_type: str, message: str) -> None:
    """Test that values that the dialect can't hold are rejected."""
    with pytest.raises(ValueError, match=message):
        sheets.cell_text(value, {}, media_type)


def test_csv_is_quoted_only_where_needed() -> None:
    """Test the CSV dialect: CRLF, doubled quotes, a header, all columns."""
    columns: dict[str, Any] = {"a": {}, 'b"': {}}
    rows = [
        {'b"': 'x"y', "a": "1,2"},
        {"a": "line\nbreak"},
        {"a": " =cmd|' /C calc'!A0"},
    ]
    text = sheets.write_sheet(columns, rows, CSV)
    assert text == (
        'a,"b"""\r\n"1,2","x""y"\r\n"line\nbreak",\r\n =cmd|\' /C calc\'!A0,\r\n'
    )
    # A reader gets the cells back
    assert list(csv.reader(io.StringIO(text, newline="")))[1] == ["1,2", 'x"y']


def test_tsv_is_never_quoted() -> None:
    """Test the TSV dialect: tabs, LF and quotes as they are."""
    text = sheets.write_sheet({"a": {}, "b": {}}, [{"a": 'x"', "b": "1,2"}], TSV)
    assert text == 'a\tb\nx"\t1,2\n'


def test_sheets_with_one_column() -> None:
    """Test that an empty cell of the only column isn't an empty line."""
    assert sheets.write_sheet({"a": {}}, [{}, {"a": "x"}], CSV) == 'a\r\n""\r\nx\r\n'
    with pytest.raises(sheets.SheetError) as caught:
        sheets.write_sheet({"a": {}}, [{"a": "x"}, {}], TSV)
    assert [path for path, _ in caught.value.errors] == [(1, "a")]


def test_every_bad_cell_is_reported() -> None:
    """Test that errors name the row and the column, and header names count."""
    with pytest.raises(sheets.SheetError) as caught:
        sheets.write_sheet({"a": {}, "b": {}}, [{"a": "\0"}, {"b": []}], CSV)
    assert [path for path, _ in caught.value.errors] == [(0, "a"), (1, "b")]
    with pytest.raises(sheets.SheetError) as caught:
        sheets.write_sheet({"a\tb": {}}, [], TSV)
    assert [path for path, _ in caught.value.errors] == [()]


# From the rows to the run request


def test_rows_become_the_checked_in_sheet() -> None:
    """Test that the rows of the example sheet are written byte for byte."""
    request, attachments, errors = build(SCHEMA, {"input": example_rows()})
    assert errors == []
    assert request["workflow_params"] == {"input": "samplesheet.csv"}
    (sheet,) = attachments
    assert sheet.name == "samplesheet.csv"
    assert sheet.media_type == "text/csv; charset=utf-8; header=present"
    assert sheet.content.encode() == (WORKFLOW / "samplesheet.csv").read_bytes()


def test_a_url_needs_no_attachment() -> None:
    """Test that a URL of a sheet is passed on as any file reference."""
    values = json.loads((WORKFLOW / "values.json").read_text("utf-8"))
    request, attachments, errors = build(SCHEMA, values)
    assert (request["workflow_params"], attachments, errors) == (values, [], [])


def test_errors_name_row_and_column() -> None:
    """Test the messages of wrong and missing cells, by row and column."""
    rows = [
        {**ROW, "sample": "S 1"},
        {"sample": "S2", "fastq_1": "https://data.example.org/x.bam"},
    ]
    request, attachments, errors = build(SCHEMA, {"input": rows, "other": 1})
    assert request is None
    assert attachments == []
    columns = SCHEMA["properties"]["inputs"]["properties"]["input"][
        "x-ga4gh-tabular-schema"
    ]["items"]["properties"]
    assert errors[:3] == [
        {
            "pointer": "/input/0/sample",
            "message": columns["sample"]["x-ga4gh-error-message"],
        },
        {"pointer": "/input/1/strandedness", "message": "A value is required."},
        {
            "pointer": "/input/1/fastq_1",
            "message": columns["fastq_1"]["x-ga4gh-error-message"],
        },
    ]
    # Errors of other inputs are reported with them
    assert [error["pointer"] for error in errors[3:]] == [""]


def test_message_of_the_rows_covers_missing_cells() -> None:
    """Test that the message of the row schema wins for a missing cell."""
    schema = sheet_schema(
        {"a": {"type": "string"}, "b": {"type": "string"}},
        items={"required": ["a", "b"], "x-ga4gh-error-message": "Fill in a and b"},
    )
    _, _, errors = build(schema, {"sheet": [{}]})
    assert errors == [{"pointer": "/sheet/0", "message": "Fill in a and b"}]


def test_missing_members_that_arent_columns_are_errors_of_the_row() -> None:
    """Test that a required member without a column has no cell to point at."""
    schema = sheet_schema({"a": {}}, items={"required": ["b"]})
    _, _, errors = build(schema, {"sheet": [{"a": "x"}]})
    assert [error["pointer"] for error in errors] == ["/sheet/0"]


def test_no_rows_and_rows_that_arent_objects() -> None:
    """Test failures of the table as a whole and of a row."""
    _, _, errors = build(SCHEMA, {"input": []})
    assert errors == [{"pointer": "/input", "message": "Give at least one row"}]
    _, _, errors = build(SCHEMA, {"input": ["x"]})
    assert [error["pointer"] for error in errors] == ["/input/0"]


def test_empty_cells_count_as_missing() -> None:
    """Test that an empty optional cell isn't checked as a file reference."""
    row = {**ROW, "fastq_2": ""}
    _, attachments, errors = build(SCHEMA, {"input": [row]})
    assert errors == []
    assert attachments[0].content.endswith("_1.fastq.gz,,auto\r\n")
    # An empty required cell is a missing one
    _, _, errors = build(SCHEMA, {"input": [{**ROW, "sample": ""}]})
    assert errors == [{"pointer": "/input/0/sample", "message": "A value is required."}]


def test_null_cells_count_as_missing() -> None:
    """Test that ``null`` can't fill a required column, even if it is allowed."""
    column = {"type": ["string", "null"]}
    schema = sheet_schema({"a": column, "b": column}, items={"required": ["a"]})
    _, _, errors = build(schema, {"sheet": [{"a": None, "b": "x"}]})
    assert errors == [{"pointer": "/sheet/0/a", "message": "A value is required."}]
    # In an optional column, it is an empty cell, whatever the column allows
    schema = sheet_schema({"a": column, "b": {"type": "string"}})
    _, attachments, errors = build(schema, {"sheet": [{"a": "x", "b": None}]})
    assert errors == []
    assert attachments[0].content == "a,b\r\nx,\r\n"


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://data.example.org/a.fq.gz", "schemes of this file reference"),
        ("a.fq.gz", "absolute URIs"),
        ("s3://bucket/a.fq.gz", "allow-list"),
    ],
)
def test_file_references_in_cells_are_checked(url: str, message: str) -> None:
    """Test the rules of file references that patterns don't express."""
    _, _, errors = form_host.build_request(
        SCHEMA, {"input": [{**ROW, "fastq_1": url}]}, ["https"], "main.nf"
    )
    assert [error["pointer"] for error in errors] == ["/input/0/fastq_1"]
    assert message in errors[0]["message"]


def test_paths_in_cells_are_rejected_without_schemes() -> None:
    """Test that cells take absolute URIs only, also without ``schemes``."""
    file = {"type": "string", "x-ga4gh-file": {"kind": "file"}}
    schema = sheet_schema({"f": file, "u": {"anyOf": [file, {"type": "integer"}]}})
    _, _, errors = build(schema, {"sheet": [{"f": "reads.bam", "u": 3}, {"u": "x"}]})
    assert [error["pointer"] for error in errors] == ["/sheet/0/f", "/sheet/1/u"]
    _, attachments, errors = build(schema, {"sheet": [{"f": "S3://b/x", "u": 3}]})
    assert errors == []
    assert attachments[0].content == "f,u\r\nS3://b/x,3\r\n"


def test_cells_that_cant_be_written_are_errors() -> None:
    """Test that errors of writing point at row and column too."""
    schema = sheet_schema({"a": {}}, annotation={"mediaType": TSV})
    _, _, errors = build(schema, {"sheet": [{"a": "x\ty"}]})
    assert [error["pointer"] for error in errors] == ["/sheet/0/a"]
    _, attachments, _ = build(schema, {"sheet": [{"a": "x"}]})
    assert attachments[0].name == "samplesheet.tsv"
    assert attachments[0].media_type == "text/tab-separated-values; charset=utf-8"


def test_sheets_through_references_and_in_objects() -> None:
    """Test sheets behind ``$ref``, in nested objects, and several of them."""
    schema = sheet_schema({"n": {"$ref": "#/$defs/count"}})
    inputs = schema["properties"]["inputs"]
    sheet = inputs["properties"]["sheet"]
    schema["$defs"] = {"count": {"type": "integer", "minimum": 1}, "sheet": sheet}
    reference = {"$ref": "#/$defs/sheet"}
    inputs["properties"] = {
        "sheet": reference,
        "group": {"type": "object", "properties": {"inner": reference}},
        "loop": {"$ref": "#/properties/inputs/properties/loop"},
    }
    values = {
        "sheet": [{"n": 1.0}],
        "group": {"inner": [{"n": 2}], "extra": 1},
    }
    request, attachments, errors = build(schema, values)
    assert errors == []
    assert request["workflow_params"] == {
        "sheet": "samplesheet.csv",
        "group": {"inner": "samplesheet-2.csv", "extra": 1},
    }
    assert [(a.name, a.content) for a in attachments] == [
        ("samplesheet.csv", "n\r\n1\r\n"),
        ("samplesheet-2.csv", "n\r\n2\r\n"),
    ]
    _, _, errors = build(schema, {**values, "group": {"inner": [{"n": 0}]}})
    assert [error["pointer"] for error in errors] == ["/group/inner/0/n"]
    # The values given are left alone
    assert values["sheet"] == [{"n": 1.0}]
    # A reference that only refers to itself describes no sheet
    assert form_host.attach_sheets(schema, {"loop": []}, ALLOWED)[0] == {"loop": []}


@pytest.mark.parametrize(
    ("annotation", "hint"),
    [
        ({"mediaType": "application/json"}, {}),
        ({"compression": "gzip"}, {}),
        ({"schemes": ["https"]}, {}),
        ({}, {"type": "object"}),
        ({}, {"items": {"type": "array"}}),
        ({}, {"items": {"type": "object", "properties": {}}}),
        ({}, {"items": {"type": "object", "properties": {"": {}}}}),
        ({}, {"items": {"$ref": "#/$defs/row"}}),
        ({}, {"items": True}),
    ],
)
def test_rows_are_taken_only_for_sheets_the_rules_cover(
    annotation: dict[str, Any], hint: dict[str, Any]
) -> None:
    """Test that rows for any other input fail as values of a string."""
    schema = sheet_schema({"a": {}}, annotation=annotation)
    sheet = schema["properties"]["inputs"]["properties"]["sheet"]
    sheet["x-ga4gh-tabular-schema"].update(hint)
    _, attachments, errors = build(schema, {"sheet": [{"a": "x"}]})
    assert attachments == []
    assert [error["pointer"] for error in errors] == ["/sheet"]
    del sheet["x-ga4gh-tabular-schema"]
    _, _, errors = build(schema, {"sheet": [{"a": "x"}]})
    assert [error["pointer"] for error in errors] == ["/sheet"]


def test_schemas_that_cant_be_used_are_errors() -> None:
    """Test an unresolvable reference and a bad pattern in the hint."""
    schema = sheet_schema({"a": {"$ref": "https://example.org/x.json"}})
    _, _, errors = build(schema, {"sheet": [{"a": "x"}]})
    assert "can't be resolved" in errors[0]["message"]
    schema = sheet_schema({"a": {"pattern": "("}})
    _, _, errors = build(schema, {"sheet": [{"a": "x"}]})
    assert "regular expression" in errors[0]["message"]


@pytest.mark.parametrize(
    "target",
    [
        {"type": "string", "x-ga4gh-file": 5, "x-ga4gh-tabular-schema": {}},
        {"type": "string", "x-ga4gh-file": {}, "x-ga4gh-tabular-schema": {}},
        {
            "type": "string",
            "x-ga4gh-file": {"kind": "file", "mediaType": []},
            "x-ga4gh-tabular-schema": {},
        },
    ],
)
def test_malformed_annotations_describe_no_sheet(target: dict[str, Any]) -> None:
    """Test annotations that the profile didn't check, behind a reference."""
    schema = sheet_schema({"a": {}}, defs={"d": {"default": target}})
    inputs = schema["properties"]["inputs"]["properties"]
    inputs["sheet"] = {"$ref": "#/$defs/d/default"}
    _, _, errors = build(schema, {"sheet": ["u"]})
    assert [error["pointer"] for error in errors] == ["/sheet"]


def test_malformed_annotations_of_columns_are_refused() -> None:
    """Test an annotation in a place that holds no schemas, behind a reference."""
    schema = sheet_schema(
        {"a": {"$ref": "#/$defs/d/default"}},
        defs={"d": {"default": {"x-ga4gh-file": 5}}},
    )
    with pytest.raises(ValidationError, match="isn't a valid schema") as caught:
        build(schema, {"sheet": [{"a": "u"}]})
    assert caught.value.json_path.endswith(".properties.a['$ref']")


def test_dynamic_references_of_columns_are_refused() -> None:
    """Test that a file reference can't hide behind ``$dynamicRef``."""
    file = {"type": "string", "x-ga4gh-file": {"kind": "file", "schemes": ["https"]}}
    schema = sheet_schema(
        {"a": {"type": "string", "$dynamicRef": "#/$defs/f"}}, defs={"f": file}
    )
    _, _, errors = build(schema, {"sheet": [{"a": "file:///etc/passwd"}]})
    assert [error["pointer"] for error in errors] == ["/sheet/0/a"]
    assert "$dynamicRef" in errors[0]["message"]


@pytest.mark.parametrize("level", ["rows", "row"])
def test_dynamic_references_around_columns_are_refused(level: str) -> None:
    """Test that the schemas of a row and of all rows are checked as well."""
    file = {"type": "string", "x-ga4gh-file": {"kind": "file", "schemes": ["https"]}}
    row = {"type": "object", "properties": {"a": file}}
    target = row if level == "row" else {"type": "array", "items": row}
    schema = sheet_schema({"a": {"type": "string"}}, defs={"r": target})
    hint = schema["properties"]["inputs"]["properties"]["sheet"][
        "x-ga4gh-tabular-schema"
    ]
    (hint["items"] if level == "row" else hint)["$dynamicRef"] = "#/$defs/r"
    _, _, errors = build(schema, {"sheet": [{"a": "file:///etc/passwd"}]})
    assert [error["pointer"] for error in errors] == ["/sheet/0/a"]
    assert "$dynamicRef" in errors[0]["message"]


FILE = {"type": "string", "x-ga4gh-file": {"kind": "file"}}


@pytest.mark.parametrize(
    ("column", "cell", "refused"),
    [
        # Only the branch that applies to the cell counts
        ({"if": {"pattern": ":"}, "then": FILE}, "plain", False),
        ({"if": {"pattern": ":"}, "then": FILE}, "file:///x", True),
        ({"if": {"pattern": ":"}, "else": FILE}, "plain", True),
        ({"if": FILE}, "plain", True),
        ({"not": {**FILE, "pattern": ":"}}, "plain", False),
        ({"anyOf": [{"allOf": [FILE], "pattern": ":"}, {}]}, "plain", False),
        ({"anyOf": [{"allOf": [FILE], "pattern": ":"}, {}]}, "file:///x", True),
        ({"oneOf": [{"allOf": [FILE], "pattern": ":"}, {}]}, "plain", False),
        ({"allOf": [FILE]}, "plain", True),
    ],
)
def test_file_rules_of_cells_apply_as_in_the_translation(
    column: dict[str, Any], cell: str, refused: bool
) -> None:
    """Test that file rules count only where their schema applies."""
    schema = sheet_schema({"a": {"type": "string", **column}})
    _, _, errors = build(schema, {"sheet": [{"a": cell}]})
    assert [error["pointer"] for error in errors] == ["/sheet/0/a"] * refused


@pytest.mark.parametrize(
    "items",
    [
        {
            "if": {"properties": {"kind": {"const": "url"}}, "required": ["kind"]},
            "then": {"properties": {"a": FILE}},
        },
        {"dependentSchemas": {"url": {"properties": {"a": FILE}}}},
    ],
)
def test_file_rules_can_depend_on_the_row(items: dict[str, Any]) -> None:
    """Test that conditions of a row are checked for each row."""
    text = {"type": "string"}
    schema = sheet_schema({"kind": text, "url": text, "a": text}, items=items)
    rows = [{"kind": "name", "a": "plain"}, {"kind": "url", "url": "x", "a": "plain"}]
    _, _, errors = build(schema, {"sheet": rows})
    assert [error["pointer"] for error in errors] == ["/sheet/1/a"]


@pytest.mark.parametrize(
    ("level", "keywords"),
    [
        ("rows", {"contains": {"properties": {"a": FILE}}}),
        ("rows", {"allOf": [{"unevaluatedItems": {"properties": {"a": FILE}}}]}),
        ("row", {"allOf": [{"unevaluatedProperties": FILE}]}),
    ],
)
def test_keywords_that_could_hide_file_rules_are_refused(
    level: str, keywords: dict[str, Any]
) -> None:
    """Test that the host fails closed where it doesn't follow a schema."""
    schema = sheet_schema({"a": {"type": "string"}})
    hint = schema["properties"]["inputs"]["properties"]["sheet"][
        "x-ga4gh-tabular-schema"
    ]
    (hint["items"] if level == "row" else hint).update(keywords)
    _, _, errors = build(schema, {"sheet": [{"a": "file:///etc/passwd"}]})
    assert [error["pointer"] for error in errors] == ["/sheet/0/a"]
    assert "which the host doesn't support" in errors[0]["message"]


def test_closed_rows_are_supported() -> None:
    """Test that ``false`` for other members or items isn't refused."""
    schema = sheet_schema(
        {"a": {"type": "string"}}, items={"unevaluatedProperties": False}
    )
    _, [sheet], errors = build(schema, {"sheet": [{"a": "x"}]})
    assert (sheet.content, errors) == ("a\r\nx\r\n", [])


def test_references_to_a_file_and_a_directory_are_refused() -> None:
    """Test that the kinds that apply to a cell must agree."""
    directory = {"type": "string", "x-ga4gh-file": {"kind": "directory"}}
    schema = sheet_schema({"a": {"type": "string", "allOf": [FILE, directory]}})
    _, _, errors = build(schema, {"sheet": [{"a": "https://x.example/b"}]})
    assert [error["pointer"] for error in errors] == ["/sheet/0/a"]
    assert "different kinds" in errors[0]["message"]


def test_members_that_arent_columns_are_refused() -> None:
    """Test that no value of a row gets lost without an error."""
    schema = sheet_schema({"a": {"type": "string"}})
    rows = [{"a": "x"}, {"a": "x", "b": 1, "c": None}, {"a": "x", "d": ""}]
    request, attachments, errors = build(schema, {"sheet": rows})
    assert (request, attachments) == (None, [])
    assert [error["pointer"] for error in errors] == ["/sheet/1"]
    assert "'b', 'c'" in errors[0]["message"]


def test_boolean_cells_can_be_empty() -> None:
    """Test that an empty cell isn't ``false``, whatever the default."""
    columns = {
        "a": {"type": "boolean", "default": True},
        "b": {"type": "boolean", "default": False},
    }
    schema = sheet_schema(columns, items={"required": ["b"]})
    _, [sheet], errors = build(schema, {"sheet": [{"b": False}]})
    assert (sheet.content, errors) == ("a,b\r\n,false\r\n", [])
    _, _, errors = build(schema, {"sheet": [{"a": True}]})
    assert errors == [{"pointer": "/sheet/0/b", "message": "A value is required."}]


def test_many_errors_are_collected_in_linear_time() -> None:
    """Test that rows with errors don't take quadratic time.

    With list lookups, these rows took about a minute.
    """
    start = time.perf_counter()
    _, _, errors = build(SCHEMA, {"input": [{}] * 12000})
    assert len(errors) == 36000
    assert time.perf_counter() - start < 30


def test_values_that_arent_an_object_are_left_to_validation() -> None:
    """Test that values of another type get the validator's error."""
    _, _, errors = build(SCHEMA, [1])
    assert [error["pointer"] for error in errors] == [""]


# Over HTTP


def test_host_shows_and_sends_the_attachment(wes: FakeWes) -> None:  # noqa: F811
    """Test that the page gets the sheet, and the WES gets it as a file."""
    rows = [{**ROW, "sample": "é"}]
    schema = copy.deepcopy(SCHEMA)
    hint = schema["properties"]["inputs"]["properties"]["input"][
        "x-ga4gh-tabular-schema"
    ]
    del hint["items"]["properties"]["sample"]["pattern"]
    content = (
        "sample,fastq_1,fastq_2,strandedness\r\n"
        "é,https://data.example.org/S1_1.fastq.gz,,auto\r\n"
    )
    shown = {
        "name": "samplesheet.csv",
        "media_type": "text/csv; charset=utf-8; header=present",
        "content": content,
    }
    body = json.dumps({"input": rows}).encode()
    with serve(schema, workflow_url="main.nf", wes_url=wes.url) as host:
        status, _, response = _request(f"{host}/api/params", body, "POST")
        assert status == 200
        assert json.loads(response)["attachments"] == [shown]
        assert wes.paths == []
        status, _, response = _request(f"{host}/api/runs", body, "POST")
        assert status == 200
        assert json.loads(response)["attachments"] == [shown]
        assert json.loads(response)["run_id"] == "run-1"
        bad = json.dumps({"input": [{}]}).encode()
        status, _, response = _request(f"{host}/api/runs", bad, "POST")
        assert status == 400
        assert "attachments" not in json.loads(response)
    assert json.loads(wes.fields["workflow_params"]) == {"input": "samplesheet.csv"}
    assert wes.files == [
        (
            "workflow_attachment",
            "samplesheet.csv",
            "text/csv; charset=utf-8; header=present",
            content.encode("utf-8"),
        )
    ]
