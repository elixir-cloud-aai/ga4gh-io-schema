# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Tests of the host of the form proof of concept (``prototype/host/``).

They cover the path from the values of the form to the WES run request,
the messages of failed validation, and the optional submission to a WES
(a local fake), over HTTP against a local host.
"""

import contextlib
import copy
import email.parser
import email.policy
import http.client
import io
import json
import re
import socketserver
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import form_host
import pytest
import register
import trs_stub

ROOT = Path(__file__).resolve().parents[1]
DEMO_SCHEMA = json.loads(
    (ROOT / "examples" / "demo" / "ga4gh-io.schema.json").read_text(encoding="utf-8")
)
DEMO_VALUES = json.loads(
    (ROOT / "examples" / "demo" / "values.json").read_text(encoding="utf-8")
)
PROFILE = DEMO_SCHEMA["$schema"]
MAPQ_MESSAGE = "The minimum mapping quality is a whole number from 0 to 60"
DEMO_REQUEST = {
    "workflow_params": {
        "io_schema_demo.reads": DEMO_VALUES["reads"],
        "io_schema_demo.min_mapq": 20,
        "io_schema_demo.read_filter": "proper_pairs",
    },
    "workflow_type": "WDL",
    "workflow_type_version": "1.1",
    "workflow_url": "demo.wdl",
}
# The example of "Error messages" in docs/specification/keywords.md
SAMPLES_SCHEMA: dict[str, Any] = {
    "$schema": PROFILE,
    "type": "object",
    "properties": {
        "inputs": {
            "type": "object",
            "properties": {
                "samples": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/sample_id"},
                    "minItems": 1,
                    "x-ga4gh-error-message": "Give at least one sample",
                },
                "control": {
                    "$ref": "#/$defs/sample_id",
                    "x-ga4gh-error-message": "The control is a sample ID such as S1",
                },
            },
            "required": ["samples"],
        }
    },
    "$defs": {
        "sample_id": {
            "type": "string",
            "pattern": "^S[0-9]+$",
            "x-ga4gh-error-message": "Sample IDs are S followed by digits, e.g., S1",
        }
    },
}


@pytest.fixture
def host() -> Iterator[str]:
    """Run the host for the demo schema on a free port.

    Yields:
        The base URL of the host.
    """
    with serve(DEMO_SCHEMA, ["https", "s3"], workflow_url="demo.wdl") as url:
        yield url


@contextlib.contextmanager
def serve(
    schema: dict[str, Any] | None, allowed: Sequence[str] = ("https",), **options: Any
) -> Iterator[str]:
    """Run a host on a free port.

    Args:
        schema: The default IO schema, if any.
        allowed: URI schemes of the allow-list.
        **options: Further arguments of :class:`form_host.FormHost`.

    Yields:
        The base URL of the host.
    """
    server = form_host.FormHost(("127.0.0.1", 0), schema, allowed, **options)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class FakeWes(ThreadingHTTPServer):
    """A fake WES: records requests and answers as configured.

    Attributes:
        url: Base URL of its WES API.
        run_answer: Status and body of the answer to ``POST /runs``.
        status_answer: Status and body of the answer to
            ``GET /runs/{id}/status``.
        fields: The form fields of the last ``POST /runs``.
        files: The files of the last ``POST /runs``: field name, file name,
            media type and content.
        paths: The paths of the requests, in order.
        authorization: The ``Authorization`` headers of the requests, in
            order (``None`` for requests without one).
        reason: Reason phrase of the answers, if not the default one.
        redirect: URL that ``POST /runs`` redirects to (302), if any.
    """

    def __init__(self) -> None:
        """Bind to a free port."""
        super().__init__(("127.0.0.1", 0), FakeWesHandler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}/ga4gh/wes/v1"
        self.run_answer: tuple[int, bytes] = (200, b'{"run_id": "run-1"}')
        self.status_answer: tuple[int, bytes] = (
            200,
            b'{"run_id": "run-1", "state": "QUEUED"}',
        )
        self.fields: dict[str, str] = {}
        self.files: list[tuple[str, str, str, bytes]] = []
        self.paths: list[str] = []
        self.authorization: list[str | None] = []
        self.reason: str | None = None
        self.redirect: str | None = None


class FakeWesHandler(BaseHTTPRequestHandler):
    """Requests to the fake WES."""

    server: FakeWes

    def do_POST(self) -> None:  # noqa: N802 - name defined by http.server
        """Record a run request and answer as configured."""
        self.server.paths.append(self.path)
        self.server.authorization.append(self.headers.get("Authorization"))
        body = self.rfile.read(int(self.headers["Content-Length"]))
        head = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
        message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
            head + body
        )
        self.server.fields = {}
        self.server.files = []
        for part in message.iter_parts():
            name = str(part.get_param("name", header="content-disposition"))
            filename = part.get_filename()
            if filename is None:
                self.server.fields[name] = part.get_content()
            else:
                self.server.files.append(
                    (
                        name,
                        filename,
                        # The parser quotes the parameters
                        str(part["Content-Type"]).replace('"', ""),
                        bytes(part.get_payload(decode=True) or b""),
                    )
                )
        if self.server.redirect is not None:
            self.send_response(302)
            self.send_header("Location", self.server.redirect)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._answer(*self.server.run_answer)

    def do_GET(self) -> None:  # noqa: N802 - name defined by http.server
        """Answer with the state of the run, as configured."""
        self.server.paths.append(self.path)
        self.server.authorization.append(self.headers.get("Authorization"))
        self._answer(*self.server.status_answer)

    def _answer(self, status: int, data: bytes) -> None:
        """Send a response.

        Args:
            status: HTTP status.
            data: The body.
        """
        self.send_response(status, self.server.reason)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(autouse=True)
def no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear the WES variables of the environment that runs the tests.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv(form_host.TOKEN_ENV, raising=False)
    monkeypatch.delenv(form_host.TOKEN_FILE_ENV, raising=False)
    monkeypatch.delenv(form_host.WES_PROFILE_ENV, raising=False)


@pytest.fixture
def wes() -> Iterator[FakeWes]:
    """Run a fake WES on a free port.

    Yields:
        The fake WES.
    """
    server = FakeWes()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def trs() -> Iterator[str]:
    """Run the TRS stub of the prototype for the demo workflow.

    Yields:
        The base URL of its TRS API.
    """
    with run_stub([trs_stub.load_workflow(ROOT / "examples" / "demo")]) as url:
        yield url


@contextlib.contextmanager
def run_stub(workflows: Sequence[trs_stub.Workflow]) -> Iterator[str]:
    """Run the TRS stub of the prototype on a free port.

    Args:
        workflows: The workflows that it serves.

    Yields:
        The base URL of its TRS API.
    """
    server = trs_stub.TrsStub(("127.0.0.1", 0), workflows)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}{trs_stub.API}"
    finally:
        server.shutdown()
        server.server_close()


def _request(
    url: str,
    body: bytes | None = None,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Send a request and return the response, also for error statuses.

    Args:
        url: URL of the request.
        body: Body of the request, if any, sent as JSON.
        method: HTTP method.
        headers: Further headers.

    Returns:
        The status, the headers and the body of the response.
    """
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def test_demo_values_become_a_run_request() -> None:
    """Test that the values of the demo give the request of the demo docs."""
    request, errors = form_host.check_values(
        DEMO_SCHEMA, DEMO_VALUES, ["https", "s3"], "demo.wdl"
    )
    assert errors == []
    assert request == DEMO_REQUEST


def test_valid_values_without_workflow_url_are_an_error() -> None:
    """Test that a request can't be built without a workflow URL."""
    request, errors = form_host.check_values(DEMO_SCHEMA, DEMO_VALUES, ["https"])
    assert request is None
    assert errors == [{"pointer": "", "message": form_host.NO_WORKFLOW_URL}]


def test_request_needs_the_language_version() -> None:
    """Test that a schema without ``descriptor_type_version`` gets an error."""
    schema = copy.deepcopy(DEMO_SCHEMA)
    del schema["x-ga4gh-workflow"]["descriptor_type_version"]
    request, errors = form_host.check_values(schema, DEMO_VALUES, ["https"], "x")
    assert request is None
    assert "descriptor type version" in errors[0]["message"]


def test_workflow_url_from_trs_or_the_descriptor_path() -> None:
    """Test the workflow URL: in TRS if known, else the descriptor's path."""
    trs = "http://trs:8080/ga4gh/trs/v2/"
    assert form_host.workflow_url(DEMO_SCHEMA, trs) == (
        "http://trs:8080/ga4gh/trs/v2/tools/ga4gh-io-schema-demo/versions/1.1.0"
        "/PLAIN_WDL/descriptor/demo.wdl"
    )
    assert form_host.workflow_url(DEMO_SCHEMA) == "demo.wdl"
    schema = copy.deepcopy(DEMO_SCHEMA)
    del schema["x-ga4gh-workflow"]["trs_version_id"]
    assert form_host.workflow_url(schema, trs) == "demo.wdl"
    del schema["x-ga4gh-workflow"]["primary_descriptor_path"]
    assert form_host.workflow_url(schema, trs) is None
    assert form_host.workflow_url(SAMPLES_SCHEMA) is None


def test_out_of_range_value_gets_the_schema_message() -> None:
    """Test that a value out of range gets ``x-ga4gh-error-message``."""
    values = {**DEMO_VALUES, "min_mapq": 61}
    params, errors = form_host.check_values(DEMO_SCHEMA, values, url="demo.wdl")
    assert params is None
    assert errors == [{"pointer": "/min_mapq", "message": MAPQ_MESSAGE}]


def test_every_failure_is_reported() -> None:
    """Test that the form gets all failures at once, one per location."""
    values = {"min_mapq": "high", "read_filter": "all", "extra": 1}
    _, errors = form_host.check_values(DEMO_SCHEMA, values)
    assert errors == [
        {"pointer": "", "message": "'reads' is a required property"},
        {
            "pointer": "",
            "message": "Additional properties are not allowed ('extra' was unexpected)",
        },
        {"pointer": "/min_mapq", "message": MAPQ_MESSAGE},
        {
            "pointer": "/read_filter",
            "message": "'all' is not one of ['none', 'proper_pairs', 'primary_only']",
        },
    ]


def test_message_covers_its_own_location_only() -> None:
    """Test the scope of a message: ``samples`` doesn't cover its items."""
    _, errors = form_host.check_values(SAMPLES_SCHEMA, {"samples": []})
    assert errors == [{"pointer": "/samples", "message": "Give at least one sample"}]
    _, errors = form_host.check_values(SAMPLES_SCHEMA, {"samples": ["S1", "x2"]})
    assert errors == [
        {
            "pointer": "/samples/1",
            "message": "Sample IDs are S followed by digits, e.g., S1",
        }
    ]


def test_outermost_message_wins() -> None:
    """Test the precedence: the property's message over the definition's."""
    values = {"samples": ["S1"], "control": "c1"}
    _, errors = form_host.check_values(SAMPLES_SCHEMA, values)
    assert errors == [
        {"pointer": "/control", "message": "The control is a sample ID such as S1"}
    ]


def test_failures_without_message_get_the_validator_message() -> None:
    """Test that a failure no message covers gets the validator's message."""
    _, errors = form_host.check_values(SAMPLES_SCHEMA, {})
    assert errors == [{"pointer": "", "message": "'samples' is a required property"}]


def test_message_in_nested_objects_and_tuples() -> None:
    """Test messages of nested properties, tuple items and in-place schemas."""
    schema = {
        "$schema": PROFILE,
        "$id": "https://example.org/nested.schema.json",
        "type": "object",
        "properties": {
            "inputs": {
                "type": "object",
                "properties": {
                    "options": {
                        "type": "object",
                        "patternProperties": {
                            "^x-": {
                                "type": "string",
                                "x-ga4gh-error-message": "Extensions are strings",
                            }
                        },
                        "additionalProperties": {
                            "allOf": [
                                {
                                    "type": "integer",
                                    "x-ga4gh-error-message": "Options are integers",
                                }
                            ]
                        },
                    },
                    "pair": {
                        "type": "array",
                        "prefixItems": [
                            {"type": "string", "x-ga4gh-error-message": "A name"}
                        ],
                        "items": {"type": "integer"},
                    },
                },
            }
        },
    }
    values = {"options": {"k": "x", "x-y": 1}, "pair": [1, "a"]}
    _, errors = form_host.check_values(schema, values)
    assert errors == [
        {"pointer": "/options/k", "message": "Options are integers"},
        {"pointer": "/options/x-y", "message": "Extensions are strings"},
        {"pointer": "/pair/0", "message": "A name"},
        {"pointer": "/pair/1", "message": "'a' is not of type 'integer'"},
    ]


def test_message_through_conditions_and_embedded_resources() -> None:
    """Test messages behind ``if``, ``dependentSchemas`` and an ``$id``.

    A message is given once per location, however many keywords fail there.
    """
    schema = {
        "$schema": PROFILE,
        "type": "object",
        "properties": {
            "inputs": {
                "type": "object",
                "properties": {
                    "code": {
                        "allOf": [
                            True,
                            {"$ref": "#/$defs/code"},
                            {"$id": "https://example.org/inline.json", "maxLength": 2},
                        ],
                        "$ref": "#/$defs/code",
                    },
                    "mode": {
                        "if": {"const": "fast"},
                        "then": {"x-ga4gh-error-message": "Fast mode is a string"},
                        "not": {"type": "integer"},
                    },
                    "deps": {
                        "dependentSchemas": {
                            "a": {"x-ga4gh-error-message": "Needs b with a"}
                        },
                        "required": ["b"],
                    },
                    "list": {"type": "array", "maxItems": 0},
                },
            }
        },
        "$defs": {
            "code": {
                "$id": "https://example.org/code.schema.json",
                "type": "string",
                "pattern": "^[A-Z]+$",
                "maxLength": 2,
                "x-ga4gh-error-message": "Codes are up to 2 capitals",
            }
        },
    }
    values = {"code": "abc", "mode": 1, "deps": {"a": 1}, "list": [1]}
    _, errors = form_host.check_values(schema, values)
    assert errors == [
        {"pointer": "/code", "message": "Codes are up to 2 capitals"},
        {"pointer": "/deps", "message": "Needs b with a"},
        {"pointer": "/list", "message": "[1] is expected to be empty"},
        {"pointer": "/mode", "message": "Fast mode is a string"},
    ]
    assert (
        form_host.error_message((schema["properties"]["inputs"], None), ["list", 0])
        is None
    )


def test_pointer_escapes_special_characters() -> None:
    """Test that keys with ``/`` and ``~`` are escaped in pointers."""
    schema = {
        "$schema": PROFILE,
        "type": "object",
        "properties": {
            "inputs": {"type": "object", "properties": {"a/b~": {"type": "string"}}}
        },
    }
    _, errors = form_host.check_values(schema, {"a/b~": 1})
    assert errors[0]["pointer"] == "/a~1b~0"


def test_file_reference_rules_are_checked() -> None:
    """Test that a file reference with a scheme not allowed is an error."""
    values = {**DEMO_VALUES, "reads": "ftp://example.org/reads.bam"}
    params, errors = form_host.check_values(DEMO_SCHEMA, values, url="demo.wdl")
    assert params is None
    assert errors[0]["pointer"] == "/reads"
    assert "ftp" in errors[0]["message"]


def test_unresolvable_reference_is_an_error() -> None:
    """Test that a reference out of the schema is reported, not fetched."""
    schema = copy.deepcopy(SAMPLES_SCHEMA)
    schema["$defs"]["sample_id"] = {"$ref": "https://example.org/missing.json"}
    _, errors = form_host.check_values(schema, {"samples": ["S1"]})
    assert errors == [
        {
            "pointer": "",
            "message": "The schema references 'https://example.org/missing.json', "
            "which can't be resolved.",
        }
    ]


def test_host_serves_the_form(host: str) -> None:
    """Test that the host serves the page, its files and the schema."""
    status, headers, body = _request(f"{host}/")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert headers["Content-Security-Policy"] == "default-src 'self'"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert b"<io-schema-form>" in body
    for path in (
        "/app.js",
        "/form.js",
        "/io-schema-form.js",
        "/outputs.js",
        "/outputs-view.js",
        "/tabs.js",
        "/theme.js",
        "/form.css",
    ):
        status, _, body = _request(f"{host}{path}")
        assert status == 200
        assert body
    status, _, body = _request(f"{host}/api/schema?x=1")
    assert status == 200
    assert json.loads(body) == DEMO_SCHEMA


#: The page's stylesheet.
FORM_CSS = Path(form_host.__file__).with_name("form.css")
#: Pairs of colour tokens of the stylesheet that must contrast, with the
#: least ratio of WCAG AA: 4.5 for text, 3 for control borders and focus
#: rings.
CONTRAST_PAIRS = [
    ("fg", "bg", 4.5),
    ("fg", "card", 4.5),
    ("muted-fg", "card", 4.5),
    ("muted-fg", "bg", 4.5),
    ("primary", "card", 4.5),
    # The buttons of a sample sheet while hovered
    ("primary-hover", "code-bg", 4.5),
    # The download links of the outputs while hovered
    ("primary-hover", "card", 4.5),
    ("primary-fg", "primary", 4.5),
    ("primary-fg", "primary-hover", 4.5),
    ("error", "card", 4.5),
    ("error", "error-bg", 4.5),
    ("fg", "warning-bg", 4.5),
    ("fg", "code-bg", 4.5),
    ("masthead-fg", "masthead-bg", 4.5),
    ("control-border", "card", 3),
    ("ring", "card", 3),
    ("ring", "bg", 3),
    ("masthead-ring", "masthead-bg", 3),
    ("warning", "warning-bg", 3),
    # The tabs: the open one in `fg` and the others in `muted-fg` (above),
    # both on `bg`; the bar under the open one in `primary`
    ("primary", "bg", 3),
    # The buttons of the colour scheme, on `masthead-bg`: text and border in
    # `masthead-fg` (above); the pressed one has the two colours swapped (the
    # same ratio); a hovered one; focus rings have the colour of the text
    ("masthead-fg", "masthead-hover", 4.5),
]


def _luminance(colour: str) -> float:
    """Return the relative luminance of a colour, as WCAG defines it.

    Args:
        colour: The colour, as ``#rrggbb``.

    Returns:
        The luminance, from 0 (black) to 1 (white).
    """
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(first: str, second: str) -> float:
    """Return the contrast ratio of two colours.

    Args:
        first: A colour, as ``#rrggbb``.
        second: Another colour, as ``#rrggbb``.

    Returns:
        The ratio, from 1 to 21.
    """
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _themes() -> dict[str, dict[str, str]]:
    """Read the colour tokens of the stylesheet, per mode.

    Returns:
        The tokens (``--name: light-dark(#rrggbb, #rrggbb)``, or
        ``--name: #rrggbb`` for both modes) of the light and the dark mode.
    """
    css = FORM_CSS.read_text(encoding="utf-8")
    colour = "#[0-9a-f]{6}"
    pairs = re.findall(rf"--([a-z-]+):\s*light-dark\(({colour}), ({colour})\);", css)
    both = dict(re.findall(rf"--([a-z-]+):\s*({colour});", css))
    return {
        "light": {**both, **{name: light for name, light, _ in pairs}},
        "dark": {**both, **{name: dark for name, _, dark in pairs}},
    }


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize(("text", "background", "least"), CONTRAST_PAIRS)
def test_page_colours_contrast(
    mode: str, text: str, background: str, least: float
) -> None:
    """Test that the colours of the page meet WCAG AA in both modes."""
    tokens = _themes()[mode]
    assert _contrast(tokens[text], tokens[background]) >= least


def _rule(selector: str) -> str:
    """Return the declarations of a rule of the stylesheet.

    Args:
        selector: The selector, as written at the start of a line.

    Returns:
        The text between the braces of the first rule with that selector.
    """
    css = FORM_CSS.read_text(encoding="utf-8")
    match = re.search(rf"^{re.escape(selector)} {{\n(.*?)^}}", css, re.M | re.S)
    assert match, f"form.css has no rule {selector}"
    return match[1]


def test_scheme_follows_the_system_unless_picked() -> None:
    """Test that one property picks the colours: the system's, or the user's."""
    assert "color-scheme: light dark;" in _rule(":root")
    for scheme in ("light", "dark"):
        rule = _rule(f':root[data-theme="{scheme}"]')
        assert rule.strip() == f"color-scheme: {scheme};"
    # Dark text colours would be pale on paper
    css = FORM_CSS.read_text(encoding="utf-8")
    assert "@media print {\n  :root[data-theme] {\n    color-scheme: light;" in css
    # The tokens are in one place: no second set for the dark mode
    assert "@media (prefers-color-scheme" not in css


def test_scheme_buttons_use_the_checked_colours() -> None:
    """Test that the buttons take the colours of ``CONTRAST_PAIRS``."""
    button = _rule(".scheme button")
    assert "background: transparent;" in button
    assert "border: 1px solid var(--masthead-fg);" in button
    assert "color: var(--masthead-fg);" in button
    assert "background: var(--masthead-hover);" in _rule(".scheme button:hover")
    pressed = _rule('.scheme button[aria-pressed="true"]')
    assert "background: var(--masthead-fg);" in pressed
    assert "color: var(--masthead-bg);" in pressed
    # In the default colour or outside, the ring is lost on a filled button
    ring = _rule(".scheme button:focus-visible")
    assert "outline-color: currentcolor;" in ring
    assert "outline-offset: -5px;" in ring


def test_scheme_applies_before_the_first_paint() -> None:
    """Test that the page runs the scheme's script before anything is painted.

    A plain script in the head blocks the parser; a module, or a script with
    ``defer`` or ``async``, could run after the page shows in another scheme.
    Inline scripts wouldn't run: the Content Security Policy blocks them.
    """
    html = Path(form_host.__file__).with_name("index.html").read_text("utf-8")
    head = html[: html.index("</head>")]
    script = '<script src="theme.js"></script>'
    assert script in head
    assert head.index(script) < head.index('rel="stylesheet"')
    assert re.findall(r"<script(?![^>]*\bsrc=)", html) == []


def test_page_loads_nothing_from_elsewhere() -> None:
    """Test that the stylesheet loads no files, so the demo works offline."""
    # CSS keywords and functions are case-insensitive
    css = FORM_CSS.read_text(encoding="utf-8").lower()
    assert "url(" not in css
    assert "@import" not in css
    assert "image-set(" not in css


def test_host_rejects_unknown_paths(host: str) -> None:
    """Test that other paths are not found, also outside the form's files."""
    for path in ("/../form_host.py", "/form_host.py", "/api/nothing"):
        status, _, _ = _request(f"{host}{path}")
        assert status == 404
    status, _, _ = _request(f"{host}/api/schema", b"{}", "POST")
    assert status == 404


def test_host_returns_the_run_request(host: str) -> None:
    """Test the values-to-request path over HTTP."""
    body = json.dumps(DEMO_VALUES).encode()
    status, _, response = _request(f"{host}/api/params", body, "POST")
    assert status == 200
    assert json.loads(response) == {"run_request": DEMO_REQUEST}


def test_host_without_wes_sends_nothing(host: str) -> None:
    """Test that without a WES the page offers no submission, and none is made."""
    status, _, response = _request(f"{host}/api/config")
    assert (status, json.loads(response)) == (200, {"wes": False, "wes_token": False})
    body = json.dumps(DEMO_VALUES).encode()
    status, _, response = _request(f"{host}/api/runs", body, "POST")
    assert status == 404
    assert json.loads(response) == {
        "errors": [{"pointer": "", "message": "No WES is configured."}]
    }


def test_host_submits_to_the_wes(wes: FakeWes) -> None:
    """Test that with a WES the request is posted there, as WES form fields."""
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=f"{wes.url}/") as host:
        status, _, response = _request(f"{host}/api/config")
        assert json.loads(response) == {"wes": True, "wes_token": False}
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/runs", body, "POST")
    assert status == 200
    assert json.loads(response) == {
        "run_request": DEMO_REQUEST,
        "run_id": "run-1",
        "state": "QUEUED",
    }
    assert wes.paths == ["/ga4gh/wes/v1/runs", "/ga4gh/wes/v1/runs/run-1/status"]
    assert wes.fields == {
        "workflow_params": json.dumps(DEMO_REQUEST["workflow_params"]),
        "workflow_type": "WDL",
        "workflow_type_version": "1.1",
        "workflow_url": "demo.wdl",
    }
    assert wes.files == []


@pytest.mark.parametrize("answer", [(500, b"{}"), (200, b"no JSON")])
def test_host_reports_a_run_without_state(
    wes: FakeWes, answer: tuple[int, bytes]
) -> None:
    """Test that a run whose state can't be read is reported with its id."""
    wes.status_answer = answer
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url) as host:
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/runs", body, "POST")
    assert status == 200
    assert json.loads(response)["run_id"] == "run-1"
    assert json.loads(response)["state"] is None


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ((500, b"{}"), "HTTP Error 500"),
        ((404, b"{}"), "HTTP Error 404"),
        ((200, b"<html>"), "Expecting value"),
        ((200, b"[]"), "The answer has no run_id."),
    ],
)
def test_host_reports_failures_of_the_wes(
    wes: FakeWes, answer: tuple[int, bytes], reason: str
) -> None:
    """Test that a WES that rejects the run, or answers no run, is a 502."""
    wes.run_answer = answer
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url) as host:
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/runs", body, "POST")
        assert status == 502
        message = json.loads(response)["errors"][0]["message"]
        assert message.startswith(f"The WES at {wes.url} failed: {reason}")
        # Invalid values are rejected before anything is sent
        status, _, response = _request(f"{host}/api/runs", b"{}", "POST")
        assert status == 400
    assert wes.paths == ["/ga4gh/wes/v1/runs"]


@pytest.mark.parametrize("failure", ["timeout", "lost connection", "502", "504"])
def test_host_says_that_the_run_may_have_started(
    wes: FakeWes, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Test that without an answer to the request, the outcome is unknown."""
    wait = threading.Event()

    original = FakeWesHandler._answer

    def answer(handler: FakeWesHandler, *_: Any) -> None:
        if failure.isdigit():
            # A gateway without an answer from the WES behind it
            original(handler, int(failure), b"")
        if failure == "timeout":
            wait.wait(10)
        handler.close_connection = True

    monkeypatch.setattr(FakeWesHandler, "_answer", answer)
    monkeypatch.setattr(form_host, "TIMEOUT", 0.5)
    try:
        with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url) as host:
            body = json.dumps(DEMO_VALUES).encode()
            status, _, response = _request(f"{host}/api/runs", body, "POST")
    finally:
        wait.set()
    assert status == 502
    message = json.loads(response)["errors"][0]["message"]
    assert message.startswith(f"The WES at {wes.url} failed: ")
    assert message.endswith("The outcome is unknown: the run may have started.")
    # It has the request
    assert wes.paths == ["/ga4gh/wes/v1/runs"]


@pytest.mark.parametrize("known", ["refused", "rejected"])
def test_host_doesnt_warn_if_no_run_started(wes: FakeWes, known: str) -> None:
    """Test that a WES that refuses the run or connection gets no warning."""
    wes.run_answer = (400, b"{}")
    url = wes.url if known == "rejected" else "http://127.0.0.1:1/ga4gh/wes/v1"
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=url) as host:
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/runs", body, "POST")
    assert status == 502
    assert "may have started" not in response.decode()


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Content-Type": "text/plain;charset=UTF-8"}, 415),
        ({"Content-Type": "application/x-www-form-urlencoded"}, 415),
        ({"Host": "attacker.example:8000"}, 403),
        ({"Origin": "https://evil.example"}, 403),
        ({"Host": "localhost:8000", "Origin": "http://localhost:8000"}, 200),
        ({"Content-Type": "Application/JSON; charset=utf-8"}, 200),
    ],
)
def test_host_takes_only_json_from_its_own_pages(
    wes: FakeWes, headers: dict[str, str], expected: int
) -> None:
    """Test that other web pages can't make the host submit runs."""
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url) as host:
        body = json.dumps(DEMO_VALUES).encode()
        for path in ("/api/params", "/api/runs"):
            status, _, _ = _request(f"{host}{path}", body, "POST", headers)
            assert status == expected
    assert len(wes.paths) == (2 if expected == 200 else 0)


def test_host_accepts_its_own_address() -> None:
    """Test that a host bound to an address takes requests for that address."""
    server = form_host.FormHost(("127.0.0.1", 0), DEMO_SCHEMA, ["https"], "x")
    port = server.server_address[1]
    # Stands in for --host 192.0.2.1: binding an address of the network
    # isn't possible everywhere tests run
    server.server_address = ("192.0.2.1", port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{port}/api/params"
        body = json.dumps(DEMO_VALUES).encode()
        headers = {"Host": f"192.0.2.1:{port}"}
        assert _request(url, body, "POST", headers)[0] == 200
        headers = {"Host": f"192.0.2.2:{port}"}
        assert _request(url, body, "POST", headers)[0] == 403
    finally:
        server.shutdown()
        server.server_close()


def test_submit_needs_a_run_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that a WES answer without ``run_id`` is an error."""

    def answer(*args: Any) -> Any:
        return {"msg": "no run"}

    monkeypatch.setattr(form_host, "_fetch_json", answer)
    with pytest.raises(ValueError, match="no run_id"):
        form_host.submit_run("http://wes", DEMO_REQUEST)


def test_host_returns_errors(host: str) -> None:
    """Test that invalid values get status 400 and the messages."""
    body = json.dumps({**DEMO_VALUES, "min_mapq": 99}).encode()
    status, _, response = _request(f"{host}/api/params", body, "POST")
    assert status == 400
    assert json.loads(response) == {
        "errors": [{"pointer": "/min_mapq", "message": MAPQ_MESSAGE}]
    }


def test_host_rejects_bad_bodies(host: str) -> None:
    """Test bodies that aren't JSON, and bodies that are too large."""
    status, _, response = _request(f"{host}/api/params", b"{", "POST")
    assert status == 400
    assert json.loads(response)["errors"][0]["message"] == "The values aren't JSON."
    deep = b"[" * 100_000
    status, _, response = _request(f"{host}/api/params", deep, "POST")
    assert status == 400
    # Only the announced length counts: the host answers without reading
    for length, expected in (
        (str(form_host.MAX_BODY + 1), 413),
        ("-1", 400),
        ("abc", 400),
    ):
        connection = http.client.HTTPConnection(urllib.parse.urlsplit(host).netloc)
        connection.putrequest("POST", "/api/params")
        connection.putheader("Content-Length", length)
        connection.endheaders()
        assert connection.getresponse().status == expected
        connection.close()


def test_host_rejects_values_nested_too_deeply(
    host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that values that parse but are too deep for validation get 400."""

    def too_deep(*args: Any) -> None:
        raise RecursionError

    monkeypatch.setattr(form_host, "check_values", too_deep)
    for path in ("/api/params", "/api/runs"):
        status, _, response = _request(f"{host}{path}", b"{}", "POST")
        assert status == 400
        message = json.loads(response)["errors"][0]["message"]
        assert message == "The values are nested too deeply."


def test_load_schema_from_a_file() -> None:
    """Test that a schema file is read and validated."""
    path = ROOT / "examples" / "demo" / "ga4gh-io.schema.json"
    assert form_host.load_schema(str(path)) == DEMO_SCHEMA


def test_load_schema_from_trs(host: str) -> None:
    """Test a schema from a URL: as it is, or in a TRS ``FileWrapper``."""
    # A host serves its schema, as it is, at /api/schema; a second one
    # serves a FileWrapper there, as TRS does
    assert form_host.load_schema(f"{host}/api/schema") == DEMO_SCHEMA
    wrapper = {"content": json.dumps(DEMO_SCHEMA), "checksum": []}
    server = form_host.FormHost(("127.0.0.1", 0), wrapper)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/api/schema"
        assert form_host.load_schema(url) == DEMO_SCHEMA
        server.schema = {"url": "https://example.org/schema.json"}
        with pytest.raises(ValueError, match="no FileWrapper"):
            form_host.load_schema(url)
    finally:
        server.shutdown()
        server.server_close()


def test_main_serves_until_interrupted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that ``main`` starts the host and stops on Ctrl+C."""

    def interrupt(self: form_host.FormHost) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(form_host.FormHost, "serve_forever", interrupt)
    assert form_host.main(["--port", "0", "--allow-scheme", "https"]) == 0
    out = capsys.readouterr().out
    assert "Serving the form on http://127.0.0.1:" in out
    assert "workflow URL: demo.wdl" in out
    assert "No WES configured: run requests are shown, not sent." in out
    demo = str(ROOT / "examples" / "demo" / "ga4gh-io.schema.json")
    argv = ["--port", "0", "--schema", demo, "--trs-url", "http://trs/ga4gh/trs/v2"]
    assert form_host.main([*argv, "--wes-url", "http://wes/ga4gh/wes/v1"]) == 0
    out = capsys.readouterr().out
    assert "workflow URL: http://trs/ga4gh/trs/v2/tools/" in out
    assert "Run requests are sent to http://wes/ga4gh/wes/v1" in out


def test_main_needs_a_trs_url_for_a_wes() -> None:
    """Test that a WES can't get a workflow URL that it can't fetch."""
    with pytest.raises(SystemExit) as exc:
        form_host.main(["--wes-url", "http://wes/ga4gh/wes/v1"])
    assert exc.value.code == 2


@pytest.mark.parametrize("option", ["--trs-url", "--wes-url"])
def test_main_rejects_urls_that_arent_http(option: str) -> None:
    """Test that TRS and WES URLs must be http(s) URLs."""
    with pytest.raises(SystemExit) as exc:
        form_host.main([option, "file:///etc/passwd"])
    assert exc.value.code == 2


@pytest.mark.parametrize("option", ["--trs-url", "--wes-url"])
def test_main_rejects_urls_with_user_information(
    option: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that a password in a URL can't reach error messages.

    Args:
        option: The option of the URL.
        capsys: Captures the error message.
    """
    with pytest.raises(SystemExit) as exc:
        form_host.main([option, "https://user:secret@trs.example.org/ga4gh"])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert "user information" in error
    assert "secret" not in error


@pytest.mark.parametrize("option", ["--trs-url", "--wes-url"])
@pytest.mark.parametrize(
    "url",
    [
        "me:s3cret@api.example.org/x",
        "https://me:s3cret@[api.example.org/x",
        "https://me:/s3cret@api.example.org/x",
        "https://me:x s3cret@api.example.org/x",
        "https://api.example.org:s3cret/x",
        "https://api.example.org/ s3cret",
        "https://api.example.org/\x1b]0;s3cret\x07",
        "https://api^s3cret/x",
        "https://:443/s3cret",
    ],
)
def test_malformed_urls_are_refused_without_repeating_them(
    capsys: pytest.CaptureFixture[str], option: str, url: str
) -> None:
    """Test that the error for a malformed URL doesn't show its password.

    Args:
        capsys: Pytest fixture capturing the output.
        option: The option that gets the URL.
        url: A URL without a scheme, one that can't be parsed, one without a
            host, and ones with characters that don't belong there.
    """
    with pytest.raises(SystemExit):
        form_host.main([option, url])

    error = capsys.readouterr().err
    assert f"argument {option}: " in error
    assert "s3cret" not in error


@pytest.mark.parametrize("option", ["--trs-url", "--wes-url"])
@pytest.mark.parametrize(
    "url",
    [
        "https://trs.example.org/ga4gh/trs/v2?token=secret",
        "https://trs.example.org/ga4gh/trs/v2#secret",
        "ftp://trs.example.org/?access_token=secret",
    ],
)
def test_main_rejects_urls_with_query_or_fragment(
    option: str, url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that a token in the query or fragment can't reach error messages.

    Args:
        option: The option of the URL.
        url: A URL with a query or a fragment.
        capsys: Captures the error message.
    """
    with pytest.raises(SystemExit) as exc:
        form_host.main([option, url])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert "query or a fragment" in error
    assert "secret" not in error


def test_host_rejects_answers_that_are_too_large(
    wes: FakeWes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that the host reads at most MAX_ANSWER bytes of an answer.

    Args:
        wes: The fake WES.
        monkeypatch: Lowers the limit.
    """
    monkeypatch.setattr(form_host, "MAX_ANSWER", 64)
    wes.run_answer = (200, json.dumps({"run_id": "r" * 64}).encode())
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url) as host:
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/runs", body, "POST")
    assert status == 502
    message = json.loads(response)["errors"][0]["message"]
    assert message.endswith("The answer is larger than 64 bytes.")
    # An answer of the limit is read
    wes.run_answer = (200, b'{"run_id": "run-1"}'.ljust(64))
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url) as host:
        status, _, response = _request(f"{host}/api/runs", body, "POST")
    assert status == 200


def test_schemas_from_urls_are_read_up_to_the_limit(
    monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    """Test that a schema from a URL is read up to MAX_ANSWER bytes.

    Args:
        monkeypatch: Lowers the limit.
        host: Base URL of a host that serves the demo schema.
    """
    monkeypatch.setattr(form_host, "MAX_ANSWER", 64)
    with pytest.raises(ValueError, match="larger than 64 bytes"):
        form_host.load_schema(f"{host}/api/schema")


def test_answers_are_not_read_past_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that the host reads at most one byte more than MAX_ANSWER.

    Args:
        monkeypatch: Lowers the limit.
    """
    monkeypatch.setattr(form_host, "MAX_ANSWER", 64)
    answer = io.BytesIO(b"x" * 1000)

    with pytest.raises(ValueError, match="larger than 64 bytes"):
        form_host._read_answer(answer)
    assert answer.tell() == 65


def test_empty_wes_url_is_no_wes() -> None:
    """Test that an empty WES URL (as Docker Compose passes it) means none."""
    assert form_host._parser().parse_args(["--wes-url", ""]).wes_url is None


def test_main_rejects_bad_schemas(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that ``main`` exits with 1 if the schema can't be used."""
    bad = tmp_path / "bad.schema.json"
    bad.write_text(json.dumps({"$schema": PROFILE}), encoding="utf-8")
    assert form_host.main(["--schema", str(bad)]) == 1
    assert "Can't use the schema" in capsys.readouterr().err
    assert form_host.main(["--schema", str(tmp_path / "missing.json")]) == 1


def test_main_rejects_a_bad_primary_descriptor_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that a path with ``..`` can't go into a TRS workflow URL."""
    schema = copy.deepcopy(DEMO_SCHEMA)
    schema["x-ga4gh-workflow"]["primary_descriptor_path"] = "../demo.wdl"
    path = tmp_path / "schema.json"
    path.write_text(json.dumps(schema), encoding="utf-8")
    argv = ["--schema", str(path), "--trs-url", "http://trs/ga4gh/trs/v2"]
    assert form_host.main(argv) == 1
    assert "primary descriptor path" in capsys.readouterr().err


def test_main_rejects_forbidden_schemes() -> None:
    """Test that schemes that can't be allowed are an argument error."""
    with pytest.raises(SystemExit) as exc:
        form_host.main(["--allow-scheme", "JavaScript"])
    assert exc.value.code == 2


def test_patterns_are_ecma_262() -> None:
    r"""Test ECMA-262 patterns: ``\p{L}`` works, ``$`` rejects a newline."""
    schema = copy.deepcopy(SAMPLES_SCHEMA)
    inputs = schema["properties"]["inputs"]
    inputs["properties"] = {
        "name": {"type": "string", "pattern": r"^\p{L}+$"},
        "tag": {"type": "string", "pattern": "^[a-z]+$"},
    }
    inputs.pop("required", None)

    _, errors = form_host.check_values(schema, {"name": "äbc", "tag": "abc\n"})

    assert [error["pointer"] for error in errors] == ["/tag"]


@pytest.mark.parametrize(
    ("tag", "value", "message"),
    [
        ({"type": "string", "pattern": "("}, "a", "isn't a valid ECMA-262"),
        (
            {
                "type": "object",
                "patternProperties": {"(": True},
                "unevaluatedProperties": False,
            },
            {"a": 1},
            "isn't a valid ECMA-262",
        ),
    ],
)
def test_invalid_pattern_is_an_error(
    tag: dict[str, Any], value: Any, message: str
) -> None:
    """Test that an invalid pattern is reported, not raised.

    Args:
        tag: The schema of the input.
        value: The value of the input.
        message: Part of the expected message.
    """
    schema = copy.deepcopy(SAMPLES_SCHEMA)
    inputs = schema["properties"]["inputs"]
    inputs["properties"] = {"tag": tag}
    inputs.pop("required", None)

    _, errors = form_host.check_values(schema, {"tag": value})

    assert errors[0]["pointer"] == ""
    assert message in errors[0]["message"]


DEMO_PICK = "tool=ga4gh-io-schema-demo&version=1.1.0&type=WDL"
DEMO_ENTRY = {
    "tool_id": "ga4gh-io-schema-demo",
    "version_id": "1.1.0",
    "descriptor_type": "WDL",
    "name": "I/O Schema demo",
}


def test_list_workflows(trs: str) -> None:
    """Test that the tool versions of a TRS are listed, per descriptor type."""
    assert form_host.list_workflows(trs) == [DEMO_ENTRY]


def test_list_workflows_needs_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that an answer that isn't a list of tools is an error."""
    answers: list[Any] = [
        {"id": "x"},
        [{"versions": []}],
        [{"id": "x", "versions": [1]}],
    ]
    for answer in answers:
        monkeypatch.setattr(form_host, "_fetch_json", lambda *a, answer=answer: answer)
        with pytest.raises(ValueError, match="list of tools"):
            form_host.list_workflows("http://trs")


def test_load_trs_schema(trs: str) -> None:
    """Test that the schema is found next to the primary descriptor in TRS."""
    schema, url, source, *_ = form_host.load_trs_schema(
        trs, "ga4gh-io-schema-demo", "1.1.0", "WDL"
    )
    assert schema == DEMO_SCHEMA
    assert url == (
        f"{trs}/tools/ga4gh-io-schema-demo/versions/1.1.0/PLAIN_WDL/descriptor/demo.wdl"
    )
    # The stub has no other URL of the descriptor than its own
    assert source == url


def test_load_trs_schema_checks_the_workflow_block() -> None:
    """Test that a schema of another tool version or type is rejected."""
    demo = trs_stub.load_workflow(ROOT / "examples" / "demo")
    other = trs_stub.Workflow(**{**demo.__dict__, "tool_id": "other"})
    with run_stub([other]) as base:
        with pytest.raises(ValueError, match="trs_tool_id"):
            form_host.load_trs_schema(base, "other", "1.1.0", "WDL")
        with pytest.raises(OSError):
            form_host.load_trs_schema(base, "other", "1.1.0", "CWL")


def test_load_trs_schema_without_descriptor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a descriptor that can't be fetched leaves the schema unverified.

    Args:
        monkeypatch: Pytest fixture for patching module attributes.
    """
    demo = trs_stub.load_workflow(ROOT / "examples" / "demo")
    fetch = form_host._fetch_json
    failed: list[str] = []

    def fail_on_descriptor(request: urllib.request.Request) -> Any:
        """Fail on the primary descriptor, fetch anything else.

        Args:
            request: The request.

        Returns:
            The parsed answer.

        Raises:
            ValueError: For the primary descriptor, as for an answer that
                isn't JSON.
        """
        if request.full_url.endswith("/descriptor"):
            failed.append(request.full_url)
            raise ValueError("not JSON")
        return fetch(request)

    monkeypatch.setattr(form_host, "_fetch_json", fail_on_descriptor)
    with run_stub([demo]) as base:
        schema, _, source, *_ = form_host.load_trs_schema(
            base, demo.tool_id, demo.version_id, "WDL"
        )

    assert failed
    assert schema["x-ga4gh-workflow"]["trs_version_id"] == demo.version_id
    assert source is None


def test_load_trs_schema_checks_the_checksum() -> None:
    """Test that a schema whose descriptor changed since is rejected (#85)."""
    demo = trs_stub.load_workflow(ROOT / "examples" / "demo")
    files = {**demo.files, demo.primary: ("PRIMARY_DESCRIPTOR", "version 1.1\n")}
    drifted = trs_stub.Workflow(**{**demo.__dict__, "files": files})
    with run_stub([drifted]) as base:
        with pytest.raises(ValueError, match=r"checksum \(sha-256\)"):
            form_host.load_trs_schema(base, demo.tool_id, demo.version_id, "WDL")


def test_load_trs_schema_takes_entries_with_more_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that entries with more or fewer fields are matched by path and type."""
    checksum = [{"checksum": "0" * 64, "type": "sha-256"}]
    files = [
        {"path": "README.md"},
        {"path": "main.wdl", "file_type": "PRIMARY_DESCRIPTOR", "checksum": checksum},
        {"path": "ga4gh-io.schema.json", "file_type": "OTHER", "checksum": checksum},
    ]
    monkeypatch.setattr(form_host, "_fetch_json", lambda *args: files)
    sources: list[Any] = []

    def load_schema(source: Any) -> dict[str, Any]:
        sources.append(source)
        return {}

    monkeypatch.setattr(form_host, "load_schema", load_schema)
    _, url, *_ = form_host.load_trs_schema("http://trs", "t", "v", "WDL")
    assert sources == [
        "http://trs/tools/t/versions/v/WDL/descriptor/ga4gh-io.schema.json"
    ]
    assert url == "http://trs/tools/t/versions/v/PLAIN_WDL/descriptor/main.wdl"


@pytest.mark.parametrize(
    ("primary", "suffix"),
    [
        ("./main.wdl", "/main.wdl"),
        ("wdl//main.wdl", "/wdl/main.wdl"),
        ("/main.wdl", ""),
        ("../main.wdl", ""),
    ],
)
def test_load_trs_schema_normalises_the_primary_descriptor_path(
    monkeypatch: pytest.MonkeyPatch, primary: str, suffix: str
) -> None:
    """Test that the workflow URL takes the normalised primary descriptor path.

    A leading ``/`` gives the URL without a path, as does a path with
    ``..``, which isn't usable; the schema is of type ``IO_SCHEMA``, which
    is found whatever the path of the primary descriptor.

    Args:
        monkeypatch: Pytest fixture.
        primary: The path of the primary descriptor, as listed.
        suffix: The end of the expected URL after ``.../descriptor``.
    """
    files = [
        {"path": primary, "file_type": "PRIMARY_DESCRIPTOR"},
        {"path": "ga4gh-io.schema.json", "file_type": "IO_SCHEMA"},
    ]
    monkeypatch.setattr(form_host, "_fetch_json", lambda *args: files)
    monkeypatch.setattr(form_host, "load_schema", lambda source: {})
    _, url, *_ = form_host.load_trs_schema("http://trs", "t", "v", "WDL")
    assert url == f"http://trs/tools/t/versions/v/PLAIN_WDL/descriptor{suffix}"


def test_load_trs_schema_names_a_nested_primary_descriptor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test the workflow URL of a primary descriptor in a directory.

    The URL ends in the path that TRS lists, so that a relative import of a
    multi-file workflow resolves to a file of the tool version.
    """
    files = [
        {"path": "workflows/main.wdl", "file_type": "PRIMARY_DESCRIPTOR"},
        {"path": "workflows/tasks/sub.wdl", "file_type": "SECONDARY_DESCRIPTOR"},
        {"path": "workflows/ga4gh-io.schema.json", "file_type": "OTHER"},
    ]
    monkeypatch.setattr(form_host, "_fetch_json", lambda *args: files)
    monkeypatch.setattr(form_host, "load_schema", lambda source: {})
    _, url, *_ = form_host.load_trs_schema("http://trs", "t", "v", "WDL")
    assert url == (
        "http://trs/tools/t/versions/v/PLAIN_WDL/descriptor/workflows/main.wdl"
    )
    assert urllib.parse.urljoin(url, "tasks/sub.wdl") == (
        "http://trs/tools/t/versions/v/PLAIN_WDL/descriptor/workflows/tasks/sub.wdl"
    )


def test_load_trs_schema_prefers_the_io_schema_file_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a file of type IO_SCHEMA wins, fetched by its path as listed."""
    files = [
        {"path": "main.wdl", "file_type": "PRIMARY_DESCRIPTOR"},
        {"path": "ga4gh-io.schema.json", "file_type": "OTHER"},
        {"path": "./io/inputs.json", "file_type": "IO_SCHEMA"},
    ]
    monkeypatch.setattr(form_host, "_fetch_json", lambda *args: files)
    sources: list[Any] = []

    def load_schema(source: Any) -> dict[str, Any]:
        sources.append(source)
        return {}

    monkeypatch.setattr(form_host, "load_schema", load_schema)
    _, url, *_ = form_host.load_trs_schema("http://trs", "t", "v", "WDL")
    assert sources == [
        "http://trs/tools/t/versions/v/WDL/descriptor/.%2Fio%2Finputs.json"
    ]
    assert url == "http://trs/tools/t/versions/v/PLAIN_WDL/descriptor/main.wdl"


def test_load_trs_schema_without_primary_descriptor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that an IO_SCHEMA file without primary descriptor gives a bare URL."""
    files = [{"path": "ga4gh-io.schema.json", "file_type": "IO_SCHEMA"}]
    monkeypatch.setattr(form_host, "_fetch_json", lambda *args: files)
    monkeypatch.setattr(form_host, "load_schema", lambda source: {})
    _, url, *_ = form_host.load_trs_schema("http://trs", "t", "v", "WDL")
    assert url == "http://trs/tools/t/versions/v/PLAIN_WDL/descriptor"


@pytest.mark.parametrize("ids", [("..", "v", "WDL"), ("t", ".", "WDL"), ("t", "v", "")])
def test_load_trs_schema_rejects_dot_ids(ids: tuple[str, str, str]) -> None:
    """Test that ids that would change the path of the TRS URL are rejected."""
    with pytest.raises(ValueError, match="aren't allowed"):
        form_host.load_trs_schema("http://trs", *ids)


def test_load_trs_schema_needs_a_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that a tool version without IO schema is an error."""
    files = [
        {"path": "main.wdl", "file_type": "PRIMARY_DESCRIPTOR"},
        {"path": "other/ga4gh-io.schema.json", "file_type": "OTHER"},
    ]
    monkeypatch.setattr(form_host, "_fetch_json", lambda *args: files)
    with pytest.raises(ValueError, match="no IO schema"):
        form_host.load_trs_schema("http://trs", "t", "v", "WDL")
    for answer in (
        {"x": 1},
        [{"path": "main.wdl", "file_type": "PRIMARY_DESCRIPTOR"}, 1],
    ):
        monkeypatch.setattr(form_host, "_fetch_json", lambda *a, answer=answer: answer)
        with pytest.raises(ValueError, match="no IO schema"):
            form_host.load_trs_schema("http://trs", "t", "v", "WDL")


def test_host_picks_a_workflow_from_trs(trs: str) -> None:
    """Test the path of the prototype: pick in TRS, fill in, get the request."""
    with serve(None, ["https", "s3"], trs_url=trs) as host:
        status, _, response = _request(f"{host}/api/config")
        assert json.loads(response) == {
            "wes": False,
            "wes_token": False,
            "workflows": [DEMO_ENTRY],
        }
        status, _, response = _request(f"{host}/api/schema")
        assert status == 404
        assert "Pick a workflow" in json.loads(response)["errors"][0]["message"]
        status, _, response = _request(f"{host}/api/schema?{DEMO_PICK}")
        assert (status, json.loads(response)) == (200, DEMO_SCHEMA)
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/params?{DEMO_PICK}", body, "POST")
        assert status == 200
        request = json.loads(response)["run_request"]
        assert request == {
            **DEMO_REQUEST,
            "workflow_url": f"{trs}/tools/ga4gh-io-schema-demo/versions/1.1.0"
            "/PLAIN_WDL/descriptor/demo.wdl",
        }
        status, _, _ = _request(f"{host}/api/params", body, "POST")
        assert status == 404


def test_host_reports_a_schema_that_doesnt_comply(tmp_path: Path) -> None:
    """Test that a schema from TRS that doesn't comply gets a short message.

    The message names the error and where it is, without the dump of the
    meta-schema that the validator's text has.

    Args:
        tmp_path: Directory of the workflow with the broken schema.
    """
    schema = copy.deepcopy(DEMO_SCHEMA)
    schema["properties"]["inputs"]["properties"]["min_mapq"]["x-ga4gh-colour"] = 1
    (tmp_path / "ga4gh-io.schema.json").write_text(json.dumps(schema), "utf-8")
    demo_wdl = ROOT / "examples" / "demo" / "demo.wdl"
    (tmp_path / "demo.wdl").write_bytes(demo_wdl.read_bytes())
    with (
        run_stub([trs_stub.load_workflow(tmp_path)]) as trs,
        serve(None, trs_url=trs) as host,
    ):
        status, _, response = _request(f"{host}/api/schema?{DEMO_PICK}")
    assert status == 502
    message = json.loads(response)["errors"][0]["message"]
    assert message == (
        f"Can't load the workflow from {trs}: the schema doesn't comply with "
        "the profile: Unevaluated properties are not allowed ('x-ga4gh-colour' "
        "was unexpected) (at $.properties.inputs.properties.min_mapq)"
    )


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ({"type": "bogus"}, "isn't a valid schema: 'bogus' is not valid"),
        (5, "isn't a valid schema: 5 is not of type"),
        ({"allOf": 5}, "isn't a valid schema: 5 is not of type"),
        ({"minLength": "x"}, "isn't a valid schema: 'x' is not of type"),
        (json.loads('{"not":' * 400 + "{}" + "}" * 400), "too deeply"),
    ],
)
def test_host_reports_references_to_malformed_schemas(
    tmp_path: Path, target: Any, reason: str
) -> None:
    """Test that the host answers, for the schema and for values (issue #183).

    Args:
        tmp_path: Directory of the workflow with the broken schema.
        target: Default of an input, to which another input refers.
        reason: Part of the message.
    """
    schema = copy.deepcopy(DEMO_SCHEMA)
    inputs = schema["properties"]["inputs"]["properties"]
    inputs["x"] = {"$ref": "#/properties/inputs/properties/y/default"}
    inputs["y"] = {"type": "object", "default": target}
    (tmp_path / "ga4gh-io.schema.json").write_text(json.dumps(schema), "utf-8")
    demo_wdl = ROOT / "examples" / "demo" / "demo.wdl"
    (tmp_path / "demo.wdl").write_bytes(demo_wdl.read_bytes())
    with (
        run_stub([trs_stub.load_workflow(tmp_path)]) as trs,
        serve(None, trs_url=trs) as host,
    ):
        for path, body, method in (
            ("schema", None, "GET"),
            ("params", b'{"x": "v"}', "POST"),
        ):
            url = f"{host}/api/{path}?{DEMO_PICK}"
            status, _, response = _request(url, body, method)
            assert status == 502
            assert reason in json.loads(response)["errors"][0]["message"]


def test_host_reports_failures_of_the_trs(trs: str) -> None:
    """Test that a workflow that can't be loaded from TRS is a 502."""
    with serve(None, trs_url=trs) as host:
        query = "tool=unknown&version=1.0.0&type=WDL"
        status, _, response = _request(f"{host}/api/schema?{query}")
        assert status == 502
        message = json.loads(response)["errors"][0]["message"]
        assert message.startswith(f"Can't load the workflow from {trs}: ")
        status, _, _ = _request(f"{host}/api/schema?tool=x")
        assert status == 404
    with serve(None, trs_url="http://127.0.0.1:9/ga4gh/trs/v2") as host:
        status, _, response = _request(f"{host}/api/config")
    assert status == 200
    config = json.loads(response)
    assert config["workflows"] == []
    assert config["trs_error"].startswith("Can't list the workflows")


def test_host_answers_api_reads_for_its_own_pages_only(host: str) -> None:
    """Test that other hosts (DNS rebinding) can't read the API."""
    headers = {"Host": "attacker.example"}
    for path in ("/api/config", "/api/schema"):
        assert _request(f"{host}{path}", headers=headers)[0] == 403
    assert _request(f"{host}/", headers=headers)[0] == 200


def test_host_without_trs_has_no_picker(host: str) -> None:
    """Test that without a TRS the page gets no list and the query is ignored."""
    status, _, response = _request(f"{host}/api/config")
    assert json.loads(response) == {"wes": False, "wes_token": False}
    status, _, response = _request(f"{host}/api/schema?{DEMO_PICK}")
    assert (status, json.loads(response)) == (200, DEMO_SCHEMA)


def test_main_with_trs_needs_no_schema(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that with a TRS URL and no schema, workflows are picked in TRS."""

    def interrupt(self: form_host.FormHost) -> None:
        assert self.schema is None
        assert self.trs_url == "http://trs/ga4gh/trs/v2"
        raise KeyboardInterrupt

    monkeypatch.setattr(form_host.FormHost, "serve_forever", interrupt)
    argv = ["--port", "0", "--trs-url", "http://trs/ga4gh/trs/v2"]
    assert form_host.main([*argv, "--wes-url", "http://wes/ga4gh/wes/v1"]) == 0
    out = capsys.readouterr().out
    assert "Workflows are picked from http://trs/ga4gh/trs/v2" in out


# A bearer token as RFC 6750 allows it (b64token), and one that the fake
# WES echoes in its answers
TOKEN = "eyJhbGciOi.J-_~+/token="


def test_read_token_from_the_environment(tmp_path: Path) -> None:
    """Test that the token comes from WES_TOKEN or the file of WES_TOKEN_FILE."""
    assert form_host.read_token({}) is None
    assert form_host.read_token({"WES_TOKEN": "", "WES_TOKEN_FILE": ""}) is None
    assert form_host.read_token({"WES_TOKEN": TOKEN}) == TOKEN
    secret = tmp_path / "token"
    # A mounted secret often ends with a line break
    secret.write_text(f"{TOKEN}\n", encoding="utf-8")
    assert form_host.read_token({"WES_TOKEN_FILE": str(secret)}) == TOKEN


@pytest.mark.parametrize(
    ("environ", "message"),
    [
        ({"WES_TOKEN": TOKEN, "WES_TOKEN_FILE": "token"}, "not both"),
        ({"WES_TOKEN_FILE": "missing"}, "Can't read the file of WES_TOKEN_FILE"),
        ({"WES_TOKEN_FILE": "empty"}, "The file of WES_TOKEN_FILE is empty"),
        ({"WES_TOKEN_FILE": "binary"}, "not UTF-8"),
        ({"WES_TOKEN": f"{TOKEN}\r\nX-Injected: 1"}, "isn't a bearer token"),
        ({"WES_TOKEN": "a token"}, "isn't a bearer token"),
        ({"WES_TOKEN": "=abc"}, "isn't a bearer token"),
    ],
)
def test_read_token_rejects_bad_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    environ: dict[str, str],
    message: str,
) -> None:
    """Test that unusable token settings are errors that don't show the token."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "token").write_text(TOKEN, encoding="utf-8")
    (tmp_path / "empty").write_text("\n", encoding="utf-8")
    (tmp_path / "binary").write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match=message) as exc:
        form_host.read_token(environ)
    assert TOKEN not in str(exc.value)
    assert "token\r\n" not in str(exc.value)


def test_host_sends_the_token_to_the_wes_only(
    wes: FakeWes, trs: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that the token goes to the WES, as a bearer token, and nowhere else."""
    sent: list[tuple[str, str | None]] = []
    urlopen = urllib.request.urlopen

    def record(request: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(request, urllib.request.Request):
            sent.append((request.full_url, request.get_header("Authorization")))
        return urlopen(request, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", record)
    with serve(
        None, ["https", "s3"], trs_url=trs, wes_url=wes.url, wes_token=TOKEN
    ) as host:
        status, _, response = _request(f"{host}/api/config")
        assert json.loads(response) == {
            "wes": True,
            "wes_token": True,
            "workflows": [DEMO_ENTRY],
        }
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/runs?{DEMO_PICK}", body, "POST")
    assert status == 200
    assert json.loads(response)["run_id"] == "run-1"
    assert wes.authorization == [f"Bearer {TOKEN}", f"Bearer {TOKEN}"]
    to_trs = [header for url, header in sent if url.startswith(trs)]
    assert to_trs
    assert to_trs == [None] * len(to_trs)
    to_wes = [header for url, header in sent if url.startswith(wes.url)]
    assert to_wes == [f"Bearer {TOKEN}", f"Bearer {TOKEN}"]


def test_host_without_token_sends_no_authorization(wes: FakeWes) -> None:
    """Test that without a token, runs are submitted without credentials."""
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url) as host:
        body = json.dumps(DEMO_VALUES).encode()
        assert _request(f"{host}/api/runs", body, "POST")[0] == 200
    assert wes.authorization == [None, None]


@pytest.mark.parametrize(
    ("run_answer", "status_answer", "reason"),
    [
        # The WES quotes the token in its reason phrase
        ((401, b"{}"), (200, b"{}"), f"bad token {TOKEN}"),
        # ... or in the run id and the state
        (
            (200, json.dumps({"run_id": TOKEN}).encode()),
            (200, json.dumps({"state": f"QUEUED {TOKEN}"}).encode()),
            None,
        ),
    ],
)
def test_token_never_reaches_the_page(
    wes: FakeWes,
    capsys: pytest.CaptureFixture[str],
    run_answer: tuple[int, bytes],
    status_answer: tuple[int, bytes],
    reason: str | None,
) -> None:
    """Test that the host's answers and output never contain the token."""
    wes.run_answer = run_answer
    wes.status_answer = status_answer
    wes.reason = reason
    with serve(
        DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url, wes_token=TOKEN
    ) as host:
        answers = [
            _request(f"{host}{path}")[2]
            for path in ("/", "/app.js", "/api/config", "/api/schema")
        ]
        body = json.dumps(DEMO_VALUES).encode()
        answers.append(_request(f"{host}/api/params", body, "POST")[2])
        answers.append(_request(f"{host}/api/runs", body, "POST")[2])
    assert wes.authorization[0] == f"Bearer {TOKEN}"
    assert b"[redacted]" in answers[-1]
    for answer in answers:
        assert TOKEN.encode() not in answer
    output = capsys.readouterr()
    assert TOKEN not in output.out + output.err


def test_submit_refuses_to_send_the_token_over_http() -> None:
    """Test that the token goes over https, or http to a loopback host only."""
    with pytest.raises(ValueError, match="over http") as exc:
        form_host.submit_run("http://wes.example/ga4gh/wes/v1", DEMO_REQUEST, TOKEN)
    assert TOKEN not in str(exc.value)


def test_main_takes_the_token_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that ``main`` passes the token to the host, and never prints it."""
    tokens: list[str | None] = []

    def interrupt(self: form_host.FormHost) -> None:
        tokens.append(self.wes_token)
        raise KeyboardInterrupt

    monkeypatch.setattr(form_host.FormHost, "serve_forever", interrupt)
    monkeypatch.setenv("WES_TOKEN", TOKEN)
    argv = ["--port", "0", "--trs-url", "http://trs/ga4gh/trs/v2"]
    for wes_url in ("https://wes.example/ga4gh/wes/v1", "http://[::1]:8081/wes"):
        assert form_host.main([*argv, "--wes-url", wes_url]) == 0
    output = capsys.readouterr()
    assert "with an access token from WES_TOKEN or WES_TOKEN_FILE" in output.out
    assert TOKEN not in output.out + output.err
    # Without a WES, the token isn't used
    assert form_host.main(argv) == 0
    output = capsys.readouterr()
    assert "WES_TOKEN or WES_TOKEN_FILE is set, but no WES" in output.err
    assert tokens == [TOKEN, TOKEN, None]


@pytest.mark.parametrize(
    ("environ", "message"),
    [
        ({"WES_TOKEN": TOKEN}, "over https only"),
        ({"WES_TOKEN": "a token"}, "isn't a bearer token"),
    ],
)
def test_main_rejects_unusable_tokens(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    environ: dict[str, str],
    message: str,
) -> None:
    """Test that a bad token, or one for a WES over plain http, is refused."""
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    argv = ["--trs-url", "http://trs/ga4gh/trs/v2"]
    with pytest.raises(SystemExit) as exc:
        form_host.main([*argv, "--wes-url", "http://wes.example/ga4gh/wes/v1"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert message in err
    assert TOKEN not in err


def test_token_is_not_passed_on_to_a_redirect(wes: FakeWes) -> None:
    """Test that a WES that redirects doesn't make the host send the token on."""
    other = FakeWes()
    other.status_answer = (200, b'{"run_id": "run-2"}')
    thread = threading.Thread(target=other.serve_forever, daemon=True)
    thread.start()
    wes.redirect = f"{other.url}/runs"
    try:
        with serve(
            DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url, wes_token=TOKEN
        ) as host:
            body = json.dumps(DEMO_VALUES).encode()
            status, _, response = _request(f"{host}/api/runs", body, "POST")
    finally:
        other.shutdown()
        other.server_close()
    assert status == 200
    assert json.loads(response)["run_id"] == "run-2"
    assert wes.authorization[0] == f"Bearer {TOKEN}"
    assert other.paths[0] == "/ga4gh/wes/v1/runs"
    assert other.authorization[0] is None


class EchoingWesHandler(socketserver.StreamRequestHandler):
    """A broken WES: answers with the request's ``Authorization`` line.

    The first request (``POST /runs``) gets a valid run, if the server's
    ``post_ok`` is set; every other request gets the ``Authorization`` line
    of the request as its status line, which isn't valid HTTP.
    """

    server: "EchoingWes"

    def handle(self) -> None:
        """Read the head of a request and answer it."""
        lines = []
        while (line := self.rfile.readline()) not in (b"\r\n", b"\n", b""):
            lines.append(line)
        length = next(
            (
                int(line.split(b":", 1)[1])
                for line in lines
                if line.lower().startswith(b"content-length:")
            ),
            0,
        )
        self.rfile.read(length)
        if lines[0].startswith(b"POST") and self.server.post_ok:
            body = b'{"run_id": "run-1"}'
            self.wfile.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                b"Content-Length: %d\r\nConnection: close\r\n\r\n%s" % (len(body), body)
            )
            return
        echo = next(line for line in lines if line.startswith(b"Authorization"))
        self.wfile.write(b"GARBAGE " + echo)


class EchoingWes(socketserver.ThreadingTCPServer):
    """A broken WES that quotes the token in a bad status line.

    Attributes:
        url: Base URL of its WES API.
        post_ok: Whether ``POST /runs`` gets a valid answer.
    """

    daemon_threads = True

    def __init__(self, post_ok: bool) -> None:
        """Bind to a free port.

        Args:
            post_ok: Whether ``POST /runs`` gets a valid answer.
        """
        super().__init__(("127.0.0.1", 0), EchoingWesHandler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}/ga4gh/wes/v1"
        self.post_ok = post_ok


@pytest.mark.parametrize("post_ok", [False, True])
def test_bad_http_from_the_wes_is_redacted(
    capsys: pytest.CaptureFixture[str], post_ok: bool
) -> None:
    """Test that answers that aren't HTTP, and quote the token, don't leak it."""
    wes = EchoingWes(post_ok)
    thread = threading.Thread(target=wes.serve_forever, daemon=True)
    thread.start()
    try:
        with serve(
            DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url, wes_token=TOKEN
        ) as host:
            body = json.dumps(DEMO_VALUES).encode()
            status, _, response = _request(f"{host}/api/runs", body, "POST")
    finally:
        wes.shutdown()
        wes.server_close()
    assert TOKEN.encode() not in response
    if post_ok:
        # Only the status request fails: the run is reported without state,
        # and nothing is printed (checked below)
        assert status == 200
        assert json.loads(response)["state"] is None
    else:
        assert status == 502
        assert "[redacted]" in json.loads(response)["errors"][0]["message"]
    output = capsys.readouterr()
    assert TOKEN not in output.out + output.err


def test_bad_http_from_the_trs_is_an_os_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a TRS that doesn't answer valid HTTP is an OSError, as other failures."""

    def bad_status_line(*args: Any, **kwargs: Any) -> Any:
        raise http.client.BadStatusLine("GARBAGE")

    monkeypatch.setattr(form_host.urllib.request, "urlopen", bad_status_line)
    with pytest.raises(OSError, match="Not a valid HTTP answer"):
        form_host.list_workflows("http://trs.invalid/ga4gh/trs/v2")
    with pytest.raises(OSError, match="Not a valid HTTP answer"):
        form_host.load_schema("http://trs.invalid/schema.json")


DEEP = b"[" * 200_000


def test_deeply_nested_answers_of_the_wes_are_errors(wes: FakeWes) -> None:
    """Test that answers nested too deeply for ``json`` are reported as failures."""
    wes.status_answer = (200, DEEP)
    with serve(DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url) as host:
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/runs", body, "POST")
        # The run exists: its id is shown, without state
        assert status == 200
        assert json.loads(response)["state"] is None
        wes.run_answer = (200, DEEP)
        status, _, response = _request(f"{host}/api/runs", body, "POST")
    assert status == 502
    message = json.loads(response)["errors"][0]["message"]
    assert message.endswith("The JSON is nested too deeply.")


def test_deeply_nested_schemas_from_urls_are_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a schema or FileWrapper nested too deeply is a ValueError."""
    for answer in (DEEP, json.dumps({"content": DEEP.decode()}).encode()):
        monkeypatch.setattr(form_host, "_open", lambda *a, answer=answer: answer)
        with pytest.raises(ValueError, match="nested too deeply"):
            form_host.load_schema("http://trs.invalid/schema.json")


def test_deeply_nested_schema_files_are_errors(tmp_path: Path) -> None:
    """Test that a schema file nested too deeply is a ValueError."""
    path = tmp_path / "ga4gh-io.schema.json"
    path.write_bytes(DEEP)
    with pytest.raises(ValueError, match="nested too deeply"):
        form_host.load_schema(str(path))


def test_config_reports_a_token_only_if_it_is_used(wes: FakeWes) -> None:
    """Test that ``wes_token`` is true only with a WES and a non-empty token."""
    for options, expected in (
        ({"wes_url": wes.url, "wes_token": ""}, False),
        ({"wes_token": TOKEN}, False),
        ({"wes_url": wes.url, "wes_token": TOKEN}, True),
    ):
        with serve(DEMO_SCHEMA, workflow_url="demo.wdl", **options) as host:
            config = json.loads(_request(f"{host}/api/config")[2])
        assert config["wes_token"] is expected


def test_failed_state_reads_are_reported_without_the_token(
    wes: FakeWes, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test that the cause of a failed state read is printed, redacted."""
    wes.status_answer = (401, b"{}")
    wes.reason = f"expired token {TOKEN}"
    with serve(
        DEMO_SCHEMA, workflow_url="demo.wdl", wes_url=wes.url, wes_token=TOKEN
    ) as host:
        body = json.dumps(DEMO_VALUES).encode()
        status, _, response = _request(f"{host}/api/runs", body, "POST")
    assert status == 200
    assert json.loads(response)["state"] is None
    err = capsys.readouterr().err
    assert "Can't read the state of the run: HTTP Error 401" in err
    assert "[redacted]" in err
    assert TOKEN not in err


# The server profile for Conquest (--wes-profile)

SHA = "0123456789abcdef0123456789abcdef01234567"
#: The request of the demo as Conquest takes it.
CONQUEST_REQUEST = {
    **DEMO_REQUEST,
    "workflow_url": "https://github.com/elixir-cloud-aai/ga4gh-io-schema",
    "workflow_engine_parameters": {
        "revision": SHA,
        "main_workflow_path": "examples/demo/demo.wdl",
    },
}


class RecordedTrsHandler(BaseHTTPRequestHandler):
    """Answers of a TRS for the demo, as ``register.py`` registers it."""

    server: "RecordedTrs"

    def do_GET(self) -> None:  # noqa: N802 - name defined by http.server
        """Answer with the files, the descriptor or the schema."""
        files = self.server.version["files"]
        descriptor, schema = (file["file_wrapper"] for file in files)
        version = "/tools/ga4gh-io-schema-demo/versions/1.1.0/WDL"
        answer = {
            f"{version}/files": [file["tool_file"] for file in files],
            f"{version}/descriptor": descriptor,
            f"{version}/descriptor/ga4gh-io.schema.json": schema,
        }[self.path]
        data = json.dumps(answer).encode()
        primary = self.path == f"{version}/descriptor"
        self.send_response(self.server.descriptor_status if primary else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class RecordedTrs(ThreadingHTTPServer):
    """A TRS with the demo's tool version.

    Attributes:
        url: Base URL of its TRS API.
        version: The registration of the version, by ``register.py``.
        descriptor: The ``FileWrapper`` of the primary descriptor.
        descriptor_status: The status of the answer with it.
    """

    def __init__(self) -> None:
        """Bind to a free port."""
        super().__init__(("127.0.0.1", 0), RecordedTrsHandler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        self.version = register.build_version_payload(SHA)
        self.descriptor: dict[str, Any] = self.version["files"][0]["file_wrapper"]
        self.descriptor_status = 200


@pytest.fixture
def recorded_trs() -> Iterator[RecordedTrs]:
    """Run a TRS that serves the demo as ``register.py`` registers it.

    Yields:
        The TRS.
    """
    server = RecordedTrs()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _post(url: str, values: Any = DEMO_VALUES) -> tuple[int, Any]:
    """Post values to the host, for the demo's tool version.

    Args:
        url: URL of the host's API, without the query.
        values: The input values.

    Returns:
        The status and the parsed body of the answer.
    """
    body = json.dumps(values).encode()
    status, _, response = _request(f"{url}?{DEMO_PICK}", body, "POST")
    return status, json.loads(response)


@pytest.mark.parametrize("form", ["raw", "blob"])
def test_conquest_profile_rewrites_the_request(
    wes: FakeWes, recorded_trs: RecordedTrs, form: str
) -> None:
    """Test that the request is shown and sent as Conquest takes it.

    Args:
        wes: The fake WES.
        recorded_trs: The TRS.
        form: The form of the descriptor's URL in TRS.
    """
    if form == "blob":
        recorded_trs.descriptor["url"] = (
            "https://github.com/elixir-cloud-aai/ga4gh-io-schema"
            f"/blob/{SHA}/examples/demo/demo.wdl"
        )
    with serve(
        None, trs_url=recorded_trs.url, wes_url=wes.url, wes_profile="conquest"
    ) as host:
        assert _post(f"{host}/api/params") == (200, {"run_request": CONQUEST_REQUEST})
        assert wes.paths == []
        status, answer = _post(f"{host}/api/runs")
    assert status == 200
    assert answer["run_request"] == CONQUEST_REQUEST
    assert wes.fields == {
        name: value if isinstance(value, str) else json.dumps(value)
        for name, value in CONQUEST_REQUEST.items()
    }


def test_without_profile_the_request_keeps_the_trs_url(
    wes: FakeWes, recorded_trs: RecordedTrs
) -> None:
    """Test that a GitHub URL in TRS doesn't change the generic request."""
    with serve(None, trs_url=recorded_trs.url, wes_url=wes.url) as host:
        status, answer = _post(f"{host}/api/runs")
    assert status == 200
    assert answer["run_request"] == {
        **DEMO_REQUEST,
        "workflow_url": f"{recorded_trs.url}/tools/ga4gh-io-schema-demo"
        "/versions/1.1.0/PLAIN_WDL/descriptor/demo.wdl",
    }
    assert set(wes.fields) == set(DEMO_REQUEST)


@pytest.mark.parametrize(
    "url", [None, 5, "https://github.com/owner/repo/blob/main/demo.wdl"]
)
def test_conquest_profile_refuses_other_urls(
    wes: FakeWes, recorded_trs: RecordedTrs, url: Any
) -> None:
    """Test that nothing is sent without a GitHub URL at a commit in TRS.

    Args:
        wes: The fake WES.
        recorded_trs: The TRS.
        url: The descriptor's URL in TRS; ``None``: none.
    """
    if url is None:
        del recorded_trs.descriptor["url"]
    else:
        recorded_trs.descriptor["url"] = url
    with serve(
        None, trs_url=recorded_trs.url, wes_url=wes.url, wes_profile="conquest"
    ) as host:
        for path in ("params", "runs"):
            status, answer = _post(f"{host}/api/{path}")
            assert status == 400
            (error,) = answer["errors"]
            assert error["pointer"] == ""
            assert "at a full commit SHA" in error["message"]
        # The errors of the values come first
        _, answer = _post(f"{host}/api/runs", {**DEMO_VALUES, "min_mapq": 61})
        assert answer["errors"] == [{"pointer": "/min_mapq", "message": MAPQ_MESSAGE}]
    assert wes.paths == []


def test_conquest_profile_refuses_another_file(
    wes: FakeWes, recorded_trs: RecordedTrs
) -> None:
    """Test that the file on GitHub is the primary descriptor that TRS lists."""
    recorded_trs.descriptor["url"] = (
        f"https://github.com/other/repo/blob/{SHA}/x/not-demo.wdl"
    )
    with serve(
        None, trs_url=recorded_trs.url, wes_url=wes.url, wes_profile="conquest"
    ) as host:
        status, answer = _post(f"{host}/api/runs")
    assert status == 400
    assert "isn't the primary descriptor" in answer["errors"][0]["message"]
    assert wes.paths == []


def test_conquest_profile_says_that_the_descriptor_is_missing(
    wes: FakeWes, recorded_trs: RecordedTrs
) -> None:
    """Test that a failure of the TRS isn't reported as a wrong registration."""
    recorded_trs.descriptor_status = 503
    with serve(
        None, trs_url=recorded_trs.url, wes_url=wes.url, wes_profile="conquest"
    ) as host:
        status, answer = _post(f"{host}/api/runs")
    assert status == 502
    assert "couldn't be fetched from the TRS" in answer["errors"][0]["message"]
    assert wes.paths == []


def test_conquest_profile_refuses_attached_files(
    wes: FakeWes, recorded_trs: RecordedTrs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that a filled-in sample sheet, which Conquest ignores, isn't sent."""
    sheet = [{"name": "s.csv", "media_type": "text/csv", "content": "a\n"}]
    monkeypatch.setattr(
        form_host, "build_request", lambda *args: (dict(DEMO_REQUEST), sheet, [])
    )
    with serve(
        None, trs_url=recorded_trs.url, wes_url=wes.url, wes_profile="conquest"
    ) as host:
        for path in ("params", "runs"):
            status, answer = _post(f"{host}/api/{path}")
            assert status == 400
            assert "ignores attached files" in answer["errors"][0]["message"]
    assert wes.paths == []


def test_conquest_profile_refuses_the_stub(wes: FakeWes, trs: str) -> None:
    """Test that the workflows of the TRS stub, which aren't on GitHub, are refused."""
    with serve(None, trs_url=trs, wes_url=wes.url, wes_profile="conquest") as host:
        status, answer = _post(f"{host}/api/runs")
    assert status == 400
    assert "Conquest runs workflows from GitHub only" in answer["errors"][0]["message"]
    assert wes.paths == []


def test_main_takes_the_wes_profile(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Test the option, the environment variable and the default."""
    profiles: list[str | None] = []

    def interrupt(self: form_host.FormHost) -> None:
        profiles.append(self.wes_profile)
        raise KeyboardInterrupt

    monkeypatch.setattr(form_host.FormHost, "serve_forever", interrupt)
    argv = ["--port", "0", "--trs-url", "http://trs/ga4gh/trs/v2"]
    assert form_host.main([*argv, "--wes-profile", "conquest"]) == 0
    assert "built for the WES profile conquest" in capsys.readouterr().out
    assert form_host.main(argv) == 0
    assert "WES profile" not in capsys.readouterr().out
    monkeypatch.setenv("WES_PROFILE", "conquest")
    assert form_host.main(argv) == 0
    assert form_host.main([*argv, "--wes-profile", ""]) == 0
    monkeypatch.setenv("WES_PROFILE", "")
    assert form_host.main(argv) == 0
    assert profiles == ["conquest", None, "conquest", None, None]


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--trs-url", "http://trs", "--wes-profile", "other"], "no WES profile"),
        (["--wes-profile", "conquest"], "needs --trs-url and no --schema"),
        (
            ["--trs-url", "http://trs", "--schema", "x", "--wes-profile", "conquest"],
            "needs --trs-url and no --schema",
        ),
    ],
)
def test_main_rejects_unusable_wes_profiles(
    capsys: pytest.CaptureFixture[str], argv: list[str], message: str
) -> None:
    """Test that an unknown profile, or one without a TRS to pick from, is refused."""
    with pytest.raises(SystemExit) as exc:
        form_host.main(argv)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


def test_load_wes_profile_adds_the_demo_scripts_to_the_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that the directory of the demo scripts is added once, at the end."""
    demo = str(form_host.DEMO_DIR)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != demo])
    form_host.load_wes_profile("conquest")
    form_host.load_wes_profile("conquest")
    assert sys.path[-1] == demo
    assert sys.path.count(demo) == 1


def test_host_script_finds_the_demo_scripts() -> None:
    """Test that the host, run as a script, can import the shared derivation.

    Pytest has ``examples/demo`` on its path (``pythonpath``); the script
    has only its own directory.
    """
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import form_host; "
        "assert 'conquest' not in sys.modules; "
        "print(form_host.load_wes_profile('conquest').__module__)"
    )
    answer = subprocess.run(
        [sys.executable, "-c", code, str(ROOT / "prototype" / "host")],
        capture_output=True,
        text=True,
        check=True,
    )
    assert answer.stdout.strip() == "conquest"
