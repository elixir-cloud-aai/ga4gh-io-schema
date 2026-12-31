# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Tests of the seeded workflows of the demo (``examples/workflows/``).

Each seeded workflow must work in the demo as the WDL demo does: its IO
schema complies with the profile, names the checksum of its primary
descriptor, and turns its example values into a WES run request, also when
the form host loads it from the TRS stub. ``examples/demo/checksums.py``
keeps the checksums current.
"""

import codecs
import contextlib
import csv
import html
import io
import json
import shutil
import struct
import threading
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import checksums
import form_host
import mock_outputs
import pytest
import trs_stub

from ga4gh_io_schema.outputs import CONFORMANT, normalise_outputs
from ga4gh_io_schema.patterns import ValuesValidator
from ga4gh_io_schema.validator import validate_schema
from ga4gh_io_schema.wes import build_run_request
from ga4gh_io_schema.workflow import check_workflow

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / "examples" / "workflows"
SEEDED = sorted(path.parent for path in WORKFLOWS.glob("*/ga4gh-io.schema.json"))
#: The sample sheet of the seeded Nextflow workflow with a sample sheet, as
#: its example values give it: the checked-in file, on the default branch.
SHEET_URL = (
    "https://raw.githubusercontent.com/elixir-cloud-aai/ga4gh-io-schema/dev/"
    "examples/workflows/samplesheet-nextflow/samplesheet.csv"
)
#: The parameters of the run request of each seeded workflow's values.
PARAMS = {
    "greetings-nextflow": {
        "names": ["Ada", "Grace", "Barbara"],
        "language": "fr",
        "times": 2,
        "shout": True,
    },
    "report-snakemake": {
        "title": "Hello from the I/O Schema demo",
        "date": "2026-11-18",
        "notes": "Rendered from an IO schema.",
        "colour": "#2ca02c",
    },
    "samplesheet-nextflow": {
        "input": SHEET_URL,
    },
    "word-count-cwl": {
        "text": {
            "class": "File",
            "location": "https://raw.githubusercontent.com/elixir-cloud-aai/"
            "ga4gh-io-schema/main/README.md",
        },
        "unit": "lines",
    },
}
#: The descriptor type of each seeded workflow: at least one per language
#: besides WDL.
TYPES = {
    "greetings-nextflow": "NFL",
    "report-snakemake": "SMK",
    "samplesheet-nextflow": "NFL",
    "word-count-cwl": "CWL",
}


def read_json(path: Path) -> Any:
    """Read a JSON file.

    Args:
        path: The file.

    Returns:
        The parsed content.
    """
    return json.loads(path.read_text(encoding="utf-8"))


def test_seeded_workflows_and_their_languages() -> None:
    """Test that CWL, Nextflow and Snakemake each have a seeded workflow."""
    types = {
        path.name: read_json(path / "ga4gh-io.schema.json")["x-ga4gh-workflow"][
            "descriptor_type"
        ]
        for path in SEEDED
    }
    assert types == TYPES


@pytest.mark.parametrize("directory", SEEDED, ids=lambda path: path.name)
def test_seeded_workflow_is_valid_and_bound(directory: Path) -> None:
    """Test that the schema complies and names its descriptor's checksum."""
    schema = read_json(directory / "ga4gh-io.schema.json")
    validate_schema(schema)
    block = schema["x-ga4gh-workflow"]
    content = (directory / block["primary_descriptor_path"]).read_bytes()
    result = check_workflow(schema, content=content)
    assert result.verified


@pytest.mark.parametrize("directory", SEEDED, ids=lambda path: path.name)
def test_seeded_values_give_a_run_request(directory: Path) -> None:
    """Test that the example values give a run request of the right type."""
    schema = read_json(directory / "ga4gh-io.schema.json")
    request = build_run_request(
        schema, read_json(directory / "values.json"), workflow_url="x"
    )
    assert request["workflow_type"] == TYPES[directory.name]
    assert request["workflow_params"] == PARAMS[directory.name]


def test_checksums_and_stub_find_the_same_workflows(tmp_path: Path) -> None:
    """Test that the checksum script and the TRS stub agree on workflows.

    Args:
        tmp_path: A directory with a workflow and one without a schema.
    """
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "ga4gh-io.schema.json").write_text("{}", "utf-8")
    (tmp_path / "b").mkdir()
    for root in (WORKFLOWS, tmp_path):
        assert checksums.workflow_dirs(root) == trs_stub.find_workflows(root)
    assert checksums.workflow_dirs(tmp_path) == [tmp_path / "a"]


def test_checksums_are_current() -> None:
    """Test that the checked-in checksums match the descriptors."""
    assert checksums.main(["--check"]) == 0


def test_checksums_of_a_missing_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that a missing directory of workflows is an error, not none."""
    assert checksums.main(["--dir", str(tmp_path / "missing")]) == 1
    assert "Can't list the workflows" in capsys.readouterr().err


def test_checksums_report_unreadable_workflows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that a workflow that can't be read is reported, not skipped."""
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        assert checksums.workflow_dirs(tmp_path) == [locked]
        assert checksums.main(["--dir", str(tmp_path), "--check"]) == 1
    finally:
        locked.chmod(0o755)
    assert "Can't read the workflow locked" in capsys.readouterr().err


def test_checksums_after_an_edit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that an edited descriptor is found, and its checksum set."""
    copy = tmp_path / "word-count-cwl"
    shutil.copytree(WORKFLOWS / "word-count-cwl", copy)
    with (copy / "wc.cwl").open("a", encoding="utf-8") as descriptor:
        descriptor.write("# edited\n")
    argv = ["--dir", str(tmp_path)]
    assert checksums.main([*argv, "--check"]) == 1
    assert "word-count-cwl: the checksum is outdated" in capsys.readouterr().err
    assert checksums.main(argv) == 0
    assert "word-count-cwl: checksum set" in capsys.readouterr().err
    assert checksums.main([*argv, "--check"]) == 0
    schema = read_json(copy / "ga4gh-io.schema.json")
    assert check_workflow(schema, content=(copy / "wc.cwl").read_bytes()).verified


def test_checksums_of_a_broken_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that a workflow that can't be read is reported, with status 1."""
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "ga4gh-io.schema.json").write_text("{}", "utf-8")
    assert checksums.main(["--dir", str(tmp_path)]) == 1
    assert "Can't read the workflow broken" in capsys.readouterr().err


@contextlib.contextmanager
def serve_seeded() -> Iterator[str]:
    """Run the TRS stub with the seeded workflows, as the demo does.

    Yields:
        The base URL of the TRS API of the stub.
    """
    server = trs_stub.TrsStub(
        ("127.0.0.1", 0), trs_stub.load_workflows([], [WORKFLOWS])
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}{trs_stub.API}"
    finally:
        server.shutdown()
        server.server_close()


def test_host_builds_run_requests_from_the_stub() -> None:
    """Test the path of the demo for each seeded workflow, over TRS."""
    with serve_seeded() as url:
        listed = form_host.list_workflows(url)
        assert {w["descriptor_type"] for w in listed} == set(TYPES.values())
        for directory in SEEDED:
            schema = read_json(directory / "ga4gh-io.schema.json")
            block = schema["x-ga4gh-workflow"]
            loaded, workflow_url, *_ = form_host.load_trs_schema(
                url,
                block["trs_tool_id"],
                block["trs_version_id"],
                block["descriptor_type"],
            )
            assert loaded == schema
            assert workflow_url is not None
            assert workflow_url.endswith(
                f"/PLAIN_{block['descriptor_type']}/descriptor/"
                f"{block['primary_descriptor_path']}"
            )
            values = read_json(directory / "values.json")
            request = build_run_request(loaded, values, workflow_url=workflow_url)
            assert request["workflow_url"].startswith(workflow_url)
            assert request["workflow_params"] == PARAMS[directory.name]


# The seeded workflow with a sample sheet (x-ga4gh-tabular-schema)

#: The directory of the seeded workflow with a sample sheet.
SHEET_WORKFLOW = WORKFLOWS / "samplesheet-nextflow"
#: The columns of its sample sheet, in the order of nf-core/rnaseq.
SHEET_COLUMNS = ["sample", "fastq_1", "fastq_2", "strandedness"]


def sheet_input() -> dict[str, Any]:
    """Read the sample-sheet input of the seeded workflow's IO schema.

    Returns:
        The schema of the input ``input``.
    """
    schema = read_json(SHEET_WORKFLOW / "ga4gh-io.schema.json")
    sheet: dict[str, Any] = schema["properties"]["inputs"]["properties"]["input"]
    return sheet


def test_sample_sheet_is_a_tabular_file_reference() -> None:
    """Test that the sheet is a CSV file reference with a tabular hint.

    The shape that "Writing tabular files" of the specification covers: an
    array of objects with the columns written in place, on a ``text/csv``
    file reference; without ``schemes``, so that a relative path (an
    attachment) is allowed.
    """
    sheet = sheet_input()
    assert sheet["x-ga4gh-file"] == {"kind": "file", "mediaType": "text/csv"}
    hint = sheet["x-ga4gh-tabular-schema"]
    assert hint["type"] == "array"
    rows = hint["items"]
    assert rows["type"] == "object"
    assert list(rows["properties"]) == SHEET_COLUMNS
    assert rows["required"] == ["sample", "fastq_1", "strandedness"]
    assert rows["properties"]["strandedness"]["enum"] == [
        "auto",
        "forward",
        "reverse",
        "unstranded",
    ]
    for name, column in rows["properties"].items():
        assert column["type"] == "string", name
        assert column["title"], name
        assert column["description"], name
        assert column["x-ga4gh-error-message"], name
    for name in ("fastq_1", "fastq_2"):
        assert rows["properties"][name]["x-ga4gh-file"]["kind"] == "file"


def test_example_values_name_the_checked_in_sheet() -> None:
    """Test that the example values point at the sheet of the checkout."""
    values = read_json(SHEET_WORKFLOW / "values.json")
    assert values == {"input": SHEET_URL}
    path = SHEET_URL.split("/ga4gh-io-schema/dev/", 1)[1]
    assert (ROOT / path) == SHEET_WORKFLOW / "samplesheet.csv"
    assert sheet_input()["examples"] == [SHEET_URL]


def test_checked_in_sheet_is_written_by_the_rules() -> None:
    """Test that the example sheet is written as the specification says.

    "Writing tabular files": UTF-8 without a byte order mark, a header with
    the columns in the order of the hint, CRLF after every record, no
    quotes where none are needed, and rows that the hint accepts (empty
    cells are absent members).
    """
    content = (SHEET_WORKFLOW / "samplesheet.csv").read_bytes()
    assert not content.startswith(codecs.BOM_UTF8)
    text = content.decode("utf-8")
    records = list(csv.reader(io.StringIO(text, newline="")))
    assert records[0] == SHEET_COLUMNS
    assert len(records) > 1
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\r\n").writerows(records)
    assert buffer.getvalue() == text
    validator = ValuesValidator(sheet_input()["x-ga4gh-tabular-schema"]["items"])
    rows = [
        {name: cell for name, cell in zip(SHEET_COLUMNS, record, strict=True) if cell}
        for record in records[1:]
    ]
    for row in rows:
        validator.validate(row)
    # An empty string is an empty cell, as an absent member is
    validator.validate({**rows[0], "fastq_2": ""})
    # Single-end and paired-end samples
    assert {"fastq_2" in row for row in rows} == {True, False}


@pytest.mark.parametrize(
    ("row", "pointer"),
    [
        ({"sample": "has space", "fastq_1": "https://x/a.fq.gz"}, "sample"),
        ({"sample": "a", "fastq_1": "https://x/a.bam"}, "fastq_1"),
        (
            {"sample": "a", "fastq_1": "https://x/a.fq.gz", "fastq_2": "a b.fq.gz"},
            "fastq_2",
        ),
        ({"sample": "a/b", "fastq_1": "https://x/a.fq.gz"}, "sample"),
        # ECMA-262: $ doesn't match before a final newline (Python's re does)
        ({"sample": "a\n", "fastq_1": "https://x/a.fq.gz"}, "sample"),
        (
            {"sample": "a", "fastq_1": "https://x/a.fq.gz", "strandedness": "up"},
            "strandedness",
        ),
    ],
)
def test_hint_rejects_wrong_rows(row: dict[str, str], pointer: str) -> None:
    """Test that the hint's rules catch wrong cells, as a grid would check.

    Args:
        row: A row with one wrong cell.
        pointer: The column of the wrong cell.
    """
    row = {"strandedness": "auto", **row}
    validator = ValuesValidator(sheet_input()["x-ga4gh-tabular-schema"]["items"])
    errors = list(validator.iter_errors(row))
    assert [list(error.path) for error in errors] == [[pointer]]


def test_workflow_checks_the_rows_as_the_hint_does() -> None:
    """Test that the descriptor checks the rows with the hint's rules.

    The hint is a hint: the workflow checks the rows itself, with the same
    patterns, schemes and values, before it uses a cell. No test runs
    Nextflow, so this compares the rules as written in the descriptor. The
    hint's patterns don't check schemes: ``x-ga4gh-file`` names them, and
    the descriptor checks them.
    """
    columns = sheet_input()["x-ga4gh-tabular-schema"]["items"]["properties"]
    descriptor = (SHEET_WORKFLOW / "main.nf").read_text(encoding="utf-8")
    assert f"/{columns['sample']['pattern']}/" in descriptor
    assert f"/{columns['fastq_1']['pattern']}/" in descriptor
    # fastq_2 has the pattern of fastq_1, or is empty
    fastq = columns["fastq_1"]["pattern"].removeprefix("^").removesuffix("$")
    assert columns["fastq_2"]["pattern"] == f"^({fastq})?$"
    for name in ("fastq_1", "fastq_2"):
        for scheme in columns[name]["x-ga4gh-file"]["schemes"]:
            assert f"'{scheme}://'" in descriptor
    assert "['fastq_1', 'fastq_2'].each" in descriptor
    assert ".ifEmpty { error" in descriptor
    # File references in cells are absolute URIs, with a host
    assert "!hasHost(url)" in descriptor
    values = ", ".join(f"'{value}'" for value in columns["strandedness"]["enum"])
    assert f"[{values}]" in descriptor


# The seeded workflow with mock outputs

#: The directory of the seeded workflow with mock outputs.
REPORT_WORKFLOW = WORKFLOWS / "report-snakemake"
#: The mock files, which stand in for the output directory of a run.
MOCK_FILES = REPORT_WORKFLOW / "mock-outputs"


def test_report_declares_outputs_of_several_kinds() -> None:
    """Test the media types and viewer hints of the declared outputs."""
    schema = read_json(REPORT_WORKFLOW / "ga4gh-io.schema.json")
    outputs = schema["properties"]["outputs"]["properties"]
    kinds = {
        name: (output["x-ga4gh-file"]["mediaType"], output.get("x-ga4gh-ui-widget"))
        for name, output in outputs.items()
    }
    assert kinds == {
        "report": ("text/html", "html-viewer"),
        "summary": ("text/csv", "table-viewer"),
        "plot": ("image/png", "custom:image-viewer"),
        "log": ("text/plain", None),
    }
    descriptor = (REPORT_WORKFLOW / "Snakefile").read_text(encoding="utf-8")
    for name, output in outputs.items():
        assert output["title"] and output["description"], name
        # A path without wildcards, which rule `all` asks for
        assert f'        "{output["x-ga4gh-output-glob"]}",' in descriptor, name
        served = mock_outputs.media_type(output["x-ga4gh-output-glob"])
        assert served.split(";")[0] == output["x-ga4gh-file"]["mediaType"], name


def test_mock_object_is_what_the_normaliser_gives() -> None:
    """Test the mock object against the reference normaliser.

    The mock files are the files that a WES lists for a completed run: the
    normaliser finds each output by its glob, leaves no file over, and gives
    the checked-in object, which conforms to ``outputs``.
    """
    files = [
        path.relative_to(MOCK_FILES).as_posix()
        for path in MOCK_FILES.rglob("*")
        if path.is_file()
    ]
    result = normalise_outputs(
        read_json(REPORT_WORKFLOW / "ga4gh-io.schema.json"),
        {"state": "COMPLETE", "outputs": {}},
        files=files,
        output_dir=mock_outputs.BASE_URI,
    )
    assert result.conformance == CONFORMANT
    assert not result.unmatched_files
    assert result.outputs == read_json(REPORT_WORKFLOW / "mock-outputs.json")


def test_mock_files_are_those_of_the_mock_values() -> None:
    """Test that the mock files fit the values that they were made from.

    No test runs Snakemake, so this compares the files with the values and
    with each other: markup is kept in the table and the log, for clients to
    escape, and escaped in the report, which has a script of its own, for
    clients to sandbox, and the plot as a ``data:`` image.
    """
    schema = read_json(REPORT_WORKFLOW / "ga4gh-io.schema.json")
    values = read_json(REPORT_WORKFLOW / "mock-values.json")
    ValuesValidator(schema["properties"]["inputs"]).validate(values)
    results = MOCK_FILES / "results"

    text = (results / "summary.csv").read_text(encoding="utf-8")
    header, *rows = csv.reader(io.StringIO(text, newline=""))
    assert header == ["word", "count"]
    words = [word.strip(".,;:!?") for word in values["notes"].split()]
    assert {word: int(count) for word, count in rows} == {
        word: words.count(word) for word in words
    }
    assert ["<b>markup</b>", "2"] in rows

    log = (results / "log.txt").read_text(encoding="utf-8")
    assert values["notes"] in log

    plot = (results / "plot.png").read_bytes()
    assert plot.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", plot[16:24])
    (length,) = struct.unpack(">I", plot[33:37])
    assert plot[37:41] == b"IDAT"
    pixels = zlib.decompress(plot[41 : 41 + length])
    assert len(pixels) == height * (1 + 3 * width)
    assert bytes.fromhex(values["colour"][1:]) in pixels

    report = (results / "report.html").read_text(encoding="utf-8")
    for name in ("title", "notes"):
        assert html.escape(values[name]) in report
        assert values[name] not in report
    image = codecs.encode(plot, "base64").decode("ascii").replace("\n", "")
    assert f'src="data:image/png;base64,{image}"' in report
    assert report.count("<script>") == 1
