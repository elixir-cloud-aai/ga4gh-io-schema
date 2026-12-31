# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Tests of the mock outputs that the host of the form serves.

They cover ``prototype/host/mock_outputs.py`` over HTTP: the normalised
outputs object with the URLs of the host, the files that it lists with their
headers, and that no other file is served.
"""

import contextlib
import http.client
import json
import shutil
import struct
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import form_host
import mock_outputs
import pytest
import test_form_host

from ga4gh_io_schema.outputs import normalise_outputs

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / "examples" / "workflows" / "report-snakemake"
SCHEMA = json.loads((WORKFLOW / "ga4gh-io.schema.json").read_text(encoding="utf-8"))
#: The query that names the workflow.
IDS = {"tool": "io-schema-report", "version": "1.1.0", "type": "SMK"}
API = "/api/outputs"
FILE = "/api/outputs/file"
#: The listed files, by output, with their media types.
FILES = {
    "report": ("results/report.html", "text/html; charset=utf-8"),
    "summary": ("results/summary.csv", "text/csv; charset=utf-8"),
    "plot": ("results/plot.png", "image/png"),
    "log": ("results/log.txt", "text/plain; charset=utf-8"),
}


@pytest.fixture
def workflow(tmp_path: Path) -> Path:
    """Copy the seeded workflow with mock outputs, to edit it.

    Args:
        tmp_path: A temporary directory.

    Returns:
        The copy, in a directory of workflows.
    """
    copy = tmp_path / "workflows" / WORKFLOW.name
    shutil.copytree(WORKFLOW, copy)
    return copy


@contextlib.contextmanager
def serve(root: Path | None, schema: dict[str, Any] | None = SCHEMA) -> Iterator[int]:
    """Run a host on a free port.

    Args:
        root: The directory of workflows with mock outputs, if any.
        schema: The default IO schema, if any.

    Yields:
        The port.
    """
    with test_form_host.serve(schema, mock_outputs_dir=root) as url:
        yield int(url.rsplit(":", 1)[1])


def ask(
    port: int, path: str, method: str = "GET", **headers: str
) -> tuple[int, http.client.HTTPMessage, bytes]:
    """Send a request to the host, with the path as it is.

    Args:
        port: The port of the host.
        path: The path and query.
        method: The HTTP method.
        **headers: Further headers.

    Returns:
        The status, the headers and the body of the response.
    """
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    with contextlib.closing(connection):
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        return response.status, response.headers, response.read()


def file_path(path: str, **query: str) -> str:
    """Build the path and query of a file on the host.

    Args:
        path: The path of the file in the output directory.
        **query: Further or other members of the query.

    Returns:
        The path and query.
    """
    return f"{FILE}?{urllib.parse.urlencode({**IDS, 'path': path, **query})}"


def list_files(workflow: Path, *uris: Any) -> None:
    """Write a normalised outputs object that lists files.

    Args:
        workflow: The directory of the workflow.
        *uris: The values of its output ``files``.
    """
    text = json.dumps({"files": uris})
    (workflow / "mock-outputs.json").write_text(text, encoding="utf-8")


def test_object_has_the_urls_of_the_host() -> None:
    """Test that the object names each file at the origin of the page."""
    with serve(WORKFLOW.parent) as port:
        status, _, body = ask(port, API)
        assert status == 200
        answer = json.loads(body)
        assert answer["schema"] == SCHEMA
        assert answer["mock_outputs"].keys() == FILES.keys()
        for name, url in answer["mock_outputs"].items():
            origin = f"http://127.0.0.1:{port}"
            assert url.startswith(f"{origin}{FILE}?"), name
            path, media_type = FILES[name]
            status, headers, body = ask(port, url.removeprefix(origin))
            assert status == 200
            assert headers["Content-Type"] == media_type
            assert body == (WORKFLOW / "mock-outputs" / path).read_bytes()


@pytest.mark.parametrize(("path", "media_type"), FILES.values())
def test_files_cannot_run_in_the_origin_of_the_page(path: str, media_type: str) -> None:
    """Test the headers of a file, whatever its type.

    Args:
        path: The path of the file.
        media_type: Its media type.
    """
    with serve(WORKFLOW.parent) as port:
        _, headers, _ = ask(port, file_path(path))
        assert headers["Content-Type"] == media_type
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers.get_all("Content-Security-Policy") == [
            "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"
        ]
        assert "Content-Disposition" not in headers
        _, headers, _ = ask(port, file_path(path, download="1"))
        name = path.removeprefix("results/")
        assert headers["Content-Disposition"] == f"attachment; filename*=UTF-8''{name}"
        assert headers["Content-Security-Policy"].startswith("sandbox;")
        # The policy of the page stays as it is, also for HEAD
        for method in ("GET", "HEAD"):
            _, headers, body = ask(port, "/", method)
            assert headers["Content-Security-Policy"] == "default-src 'self'"
            assert bool(body) == (method == "GET")


@pytest.mark.parametrize(
    ("name", "media_type"),
    [
        ("plot.jpg", "image/jpeg"),
        ("plot.JPEG", "image/jpeg"),
        ("counts.tsv", "text/tab-separated-values; charset=utf-8"),
        # Can hold scripts: only bytes, which no viewer of the page takes
        ("plot.svg", "application/octet-stream"),
        ("page.xhtml", "application/octet-stream"),
        ("no-extension", "application/octet-stream"),
    ],
)
def test_media_types_that_the_viewers_check(name: str, media_type: str) -> None:
    """Test the media types by which the page picks or refuses a viewer.

    Args:
        name: The name of a file.
        media_type: Its media type.
    """
    assert mock_outputs.media_type(f"results/{name}") == media_type


def test_head_does_not_read_the_file(
    workflow: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that HEAD gives the size of a file that is too large to read.

    Args:
        workflow: A workflow to edit.
        monkeypatch: Pytest's monkeypatch fixture.
    """
    size = 2**40
    with (workflow / "mock-outputs" / "results" / "plot.png").open("wb") as file:
        file.truncate(size)  # Sparse: takes no space
    contents: list[bool] = []
    load = mock_outputs.load

    def record(*args: Any, **kwargs: Any) -> Any:
        found = load(*args, **kwargs)
        contents.append(bool(found and found[1]))
        return found

    monkeypatch.setattr(mock_outputs, "load", record)
    path = file_path("results/plot.png")
    with serve(workflow.parent) as port:
        status, headers, _ = ask(port, path, "HEAD")
        assert (status, headers["Content-Length"]) == (200, str(size))
        # Nor does a request with a limit
        for method in ("GET", "HEAD"):
            assert ask(port, f"{path}&max_bytes=10", method)[0] == 413
    assert contents == [False] * 3


def test_limit_of_a_file() -> None:
    """Test the largest size that a request accepts, and wrong limits."""
    path = file_path("results/log.txt")
    content = (WORKFLOW / "mock-outputs" / "results" / "log.txt").read_bytes()
    with serve(WORKFLOW.parent) as port:
        assert ask(port, f"{path}&max_bytes={len(content)}")[2] == content
        status, headers, body = ask(port, f"{path}&max_bytes={len(content) - 1}")
        assert status == 413
        assert headers["Content-Type"] == "application/json"
        assert json.loads(body) == {"msg": "The file is too large"}
        for wrong in ("x", "-1", "1.5", "%C2%B2", "9" * 20):
            assert ask(port, f"{path}&max_bytes={wrong}")[0] == 400


def png(width: int, height: int) -> bytes:
    """Build the start of a PNG file.

    Args:
        width: Its width in pixels.
        height: Its height in pixels.

    Returns:
        The signature and the start of the header chunk.
    """
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", width, height)


def jpeg(width: int, height: int, before: bytes = b"", marker: int = 0xC0) -> bytes:
    """Build the start of a JPEG file.

    Args:
        width: Its width in pixels.
        height: Its height in pixels.
        before: What comes before the frame header.
        marker: The second byte of the marker of the frame header.

    Returns:
        The start of the file, up to the size in the frame header.
    """
    frame = struct.pack(">BBHBHH", 0xFF, marker, 17, 8, height, width)
    return b"\xff\xd8" + before + frame


#: A JPEG segment that holds the start of another image, as EXIF data does.
THUMBNAIL = b"\xff\xe1" + struct.pack(">H", 2 + len(jpeg(1, 1))) + jpeg(1, 1)


@pytest.mark.parametrize(
    ("data", "count"),
    [
        (png(640, 480), 640 * 480),
        (png(2**31 - 1, 2**31 - 1), (2**31 - 1) ** 2),
        (jpeg(640, 480), 640 * 480),
        (jpeg(65535, 65535, marker=0xC2), 65535**2),
        # The size of the image, not that of the thumbnail before it
        (jpeg(640, 480, THUMBNAIL), 640 * 480),
        # A table, whose marker is among those of the frame headers
        (jpeg(640, 480, b"\xff\xc4\x00\x04\x00\x00"), 640 * 480),
        (jpeg(640, 480, b"\xff\xff"), 640 * 480),
        # No size, or not where decoders look for it
        (png(0, 480), None),
        (jpeg(640, 0), None),
        (png(640, 480)[:-1], None),
        (jpeg(640, 480)[:-1], None),
        (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIDAT" + b"\x00\x00\x00\x01" * 2, None),
        (b"\xff\xd8", None),
        (b"\xff\xd8\xff", None),
        (jpeg(640, 480, b"\x00"), None),
        (jpeg(640, 480, b"\xff\xda\x00\x02"), None),
        (jpeg(640, 480, b"\xff\xe1\x00\x00"), None),
        (jpeg(640, 480, b"\xff\xe1\xff\xff"), None),
        # As many steps as are read, and one more
        (jpeg(640, 480, b"\xff" * 999), 640 * 480),
        (jpeg(640, 480, b"\xff" * 1000), None),
        (jpeg(640, 480, THUMBNAIL * 1000), None),
        # As many scans as are decoded, and one more
        (jpeg(640, 480) + b"\xff\xda" * 100, 640 * 480),
        (jpeg(640, 480) + b"\xff\xda" * 101, None),
        # Browsers show these by their content, whatever the media type
        (b"GIF89a\x01\x00\x01\x00", None),
        (b"RIFF\x00\x00\x00\x00WEBPVP8X", None),
        (b"", None),
    ],
)
def test_pixels_of_an_image(data: bytes, count: int | None) -> None:
    """Test the number of pixels that a decoder would allocate.

    Args:
        data: The start of a file.
        count: The number of pixels, or ``None`` if it's unknown.
    """
    assert mock_outputs.pixels(data) == count


def test_limit_of_the_pixels(workflow: Path) -> None:
    """Test that a small file with a huge image isn't served to a viewer."""
    path = file_path("results/plot.png")
    plot = workflow / "mock-outputs" / "results" / "plot.png"
    content = plot.read_bytes()
    count = mock_outputs.pixels(content)
    assert count is not None
    with serve(workflow.parent) as port:
        assert ask(port, f"{path}&max_pixels={count}")[2] == content
        assert ask(port, f"{path}&max_pixels={count - 1}")[0] == 413
        for data in (png(50_000, 50_000), b"GIF89a\x01\x00\x01\x00"):
            plot.write_bytes(data)
            status, headers, body = ask(port, f"{path}&max_pixels=25000000")
            assert status == 413
            assert headers["Content-Type"] == "application/json"
            assert json.loads(body) == {
                "msg": "The image has too many pixels, or isn't PNG or JPEG"
            }
            # HEAD doesn't read the file; downloads have no limit
            assert ask(port, f"{path}&max_pixels=1", "HEAD")[0] == 200
            assert ask(port, f"{path}&download=1")[2] == data
        assert ask(port, f"{path}&max_pixels=x")[0] == 400


def test_only_get_and_head() -> None:
    """Test that HEAD gives the headers of GET, and other methods nothing."""
    path = file_path("results/report.html")
    with serve(WORKFLOW.parent) as port:
        _, got, content = ask(port, path)
        status, headers, body = ask(port, path, "HEAD")
        assert (status, body) == (200, b"")
        assert headers["Content-Length"] == str(len(content))
        for name in ("Content-Type", "Content-Security-Policy"):
            assert headers[name] == got[name]
        assert ask(port, path, "POST")[0] == 404
        for method in ("PUT", "DELETE", "OPTIONS"):
            assert ask(port, path, method)[0] == 501


@pytest.mark.parametrize(
    "path",
    [
        "",
        ".",
        "results",
        "results/",
        "results/unlisted.txt",
        "../ga4gh-io.schema.json",
        "../mock-outputs.json",
        "results/../../Snakefile",
        "results/../results/log.txt",
        "results//log.txt",
        "/etc/passwd",
        "results/log.txt\x00",
        "results%2Flog.txt",
        "..\\Snakefile",
    ],
)
def test_unlisted_paths_are_refused(workflow: Path, path: str) -> None:
    """Test that a path that the object doesn't list is not found.

    Args:
        workflow: The workflow, with a file that isn't listed.
        path: The path.
    """
    (workflow / "mock-outputs" / "results" / "unlisted.txt").write_text("x", "utf-8")
    with serve(workflow.parent) as port:
        assert ask(port, file_path(path))[0] == 404
        # Listed files are served, so the workflow is found
        assert ask(port, file_path("results/log.txt"))[0] == 200


@pytest.mark.parametrize(
    "rest",
    [
        "",
        "../Snakefile",
        "%2E%2E/Snakefile",
        "results/%2e%2e/%2e%2e/Snakefile",
        "..%2FSnakefile",
        "..%5CSnakefile",
        "/etc/passwd",
        "results/./log.txt",
        "results/log.txt?x=1",
        "results/log.txt#x",
        "results/log%0A.txt",
        "results/%FF",
        "results/100%.txt",
        "c:/log.txt",
    ],
)
def test_listed_paths_are_checked(workflow: Path, rest: str) -> None:
    """Test that an object that lists an unsafe path is an error.

    Args:
        workflow: The workflow.
        rest: What follows the output directory in the listed URI.
    """
    uri = mock_outputs.BASE_URI + rest
    # The reference normaliser skips the same URIs in a listing
    result = normalise_outputs(
        SCHEMA,
        {"state": "COMPLETE", "outputs": {}},
        files=[uri],
        output_dir=mock_outputs.BASE_URI,
    )
    assert len(result.skipped_files) == 1
    list_files(workflow, uri)
    with serve(workflow.parent) as port:
        paths = (API, file_path(rest), file_path("../Snakefile"))
        for path in paths:
            status, _, body = ask(port, path)
            assert status == 500
            (error,) = json.loads(body)["errors"]
            assert error["message"].startswith("Can't read the mock outputs: ")


def test_listed_names_are_encoded(workflow: Path) -> None:
    """Test a listed name with special characters, and other values."""
    name = "50% ä&b.dat"
    (workflow / "mock-outputs" / name).write_bytes(b"\x00\x01")
    uri = mock_outputs.BASE_URI + urllib.parse.quote(name)
    list_files(workflow, uri, 7, "https://example.org/other")
    with serve(workflow.parent) as port:
        url, *others = json.loads(ask(port, API)[2])["mock_outputs"]["files"]
        assert others == [7, "https://example.org/other"]
        path = url.removeprefix(f"http://127.0.0.1:{port}")
        status, headers, body = ask(port, f"{path}&download=1")
    assert (status, body) == (200, b"\x00\x01")
    assert headers["Content-Type"] == "application/octet-stream"
    assert headers["Content-Disposition"] == (
        "attachment; filename*=UTF-8''50%25%20%C3%A4%26b.dat"
    )


def test_download_names_do_not_pose_as_others() -> None:
    """Test that a name loses characters that change the direction of text."""
    marks = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    for mark in marks:
        name = mock_outputs.attachment(f"results/a{mark}gnp.exe")
        assert name == "attachment; filename*=UTF-8''a%EF%BF%BDgnp.exe"


@pytest.mark.parametrize("linked", ["file", "directory", "files", "object", "workflow"])
def test_links_are_not_followed(workflow: Path, tmp_path: Path, linked: str) -> None:
    """Test that a link out of the directory of workflows leads nowhere.

    Args:
        workflow: The workflow.
        tmp_path: The directory above that of the workflows.
        linked: What is replaced with a link to its copy outside.
    """
    path = {
        "file": workflow / "mock-outputs" / "results" / "log.txt",
        "directory": workflow / "mock-outputs" / "results",
        "files": workflow / "mock-outputs",
        "object": workflow / "mock-outputs.json",
        "workflow": workflow,
    }[linked]
    outside = tmp_path / "outside"
    path.rename(outside)
    path.symlink_to(outside)
    with serve(workflow.parent) as port:
        assert ask(port, file_path("results/log.txt"))[0] == 404


def test_links_to_themselves_lead_nowhere(workflow: Path) -> None:
    """Test a loop: resolving one is a ``RuntimeError`` before Python 3.13."""
    broken = workflow.parent / "a-broken-one"
    broken.mkdir()
    (broken / "ga4gh-io.schema.json").symlink_to("ga4gh-io.schema.json")
    log = workflow / "mock-outputs" / "results" / "log.txt"
    log.unlink()
    log.symlink_to(log.name)
    with serve(workflow.parent) as port:
        assert ask(port, file_path("results/summary.csv"))[0] == 200
        assert ask(port, file_path("results/log.txt"))[0] == 404


def test_directory_of_workflows_may_be_a_link(workflow: Path, tmp_path: Path) -> None:
    """Test that a checkout behind a link works."""
    link = tmp_path / "link"
    link.symlink_to(workflow.parent)
    with serve(link) as port:
        assert ask(port, file_path("results/log.txt"))[0] == 200


def test_missing_and_special_files_are_not_found(workflow: Path) -> None:
    """Test a listed file that is missing, and one that is a directory."""
    list_files(
        workflow, mock_outputs.BASE_URI + "gone", mock_outputs.BASE_URI + "results"
    )
    with serve(workflow.parent) as port:
        assert ask(port, file_path("gone"))[0] == 404
        assert ask(port, file_path("results"))[0] == 404


def test_edits_show_without_a_restart(workflow: Path) -> None:
    """Test that the object and the files are read on each request."""
    with serve(workflow.parent) as port:
        (workflow / "mock-outputs" / "results" / "log.txt").write_text("new", "utf-8")
        assert ask(port, file_path("results/log.txt"))[2] == b"new"
        list_files(workflow)
        assert json.loads(ask(port, API)[2])["mock_outputs"] == {"files": []}
        assert ask(port, file_path("results/log.txt"))[0] == 404
        (workflow / "mock-outputs.json").write_text("{", "utf-8")
        assert ask(port, API)[0] == 500


def test_workflows_without_mock_outputs(workflow: Path) -> None:
    """Test a host without the option, and workflows without an object."""
    nothing = {"schema": SCHEMA, "mock_outputs": None}
    with serve(None) as port:
        assert json.loads(ask(port, API)[2]) == nothing
        assert ask(port, file_path("results/log.txt"))[0] == 404
    # Files and broken workflows next to it are left out
    (workflow.parent / "a-file").write_text("x", "utf-8")
    (workflow.parent / "broken").mkdir()
    (workflow.parent / "broken" / "ga4gh-io.schema.json").write_text("{", "utf-8")
    with serve(workflow.parent) as port:
        assert ask(port, file_path("results/log.txt", tool="other"))[0] == 404
        assert ask(port, f"{FILE}?path=results/log.txt")[0] == 404
        (workflow / "mock-outputs.json").unlink()
        assert json.loads(ask(port, API)[2]) == nothing
    unnamed = {k: v for k, v in SCHEMA.items() if k != "x-ga4gh-workflow"}
    with serve(workflow.parent, unnamed) as port:
        assert json.loads(ask(port, API)[2])["mock_outputs"] is None


def test_no_pick_without_a_default_schema() -> None:
    """Test that a request that picks no workflow gets the error of the schema."""
    with serve(WORKFLOW.parent, None) as port:
        assert ask(port, API)[0] == 404


def test_main_takes_the_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that ``main`` passes the option to the host, which has no default.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    directories: list[Path | None] = []

    def interrupt(self: form_host.FormHost) -> None:
        directories.append(self.mock_outputs_dir)
        raise KeyboardInterrupt

    monkeypatch.setattr(form_host.FormHost, "serve_forever", interrupt)
    argv = ["--port", "0", "--trs-url", "http://trs/ga4gh/trs/v2"]
    assert form_host.main(argv) == 0
    assert form_host.main([*argv, "--mock-outputs-dir", "some/workflows"]) == 0
    assert directories == [None, Path("some/workflows")]


def test_ids_of_a_schema() -> None:
    """Test that ids that are missing or not text give no workflow."""
    assert mock_outputs.workflow_key(SCHEMA) == tuple(IDS.values())
    assert mock_outputs.workflow_key([]) is None
    assert mock_outputs.workflow_key({"x-ga4gh-workflow": {"trs_tool_id": 1}}) is None


def test_foreign_pages_are_refused() -> None:
    """Test that the API of the outputs has the origin check of the others."""
    with serve(WORKFLOW.parent) as port:
        for path in (API, file_path("results/log.txt")):
            assert ask(port, path, Host="evil.example")[0] == 403
            assert ask(port, path, Origin="https://evil.example")[0] == 403
