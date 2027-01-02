# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Host of the form proof of concept: serves a form for one IO schema.

A proof of concept, not a product (see ``docs/adoption/form.md``). The host
validates the IO schema once, at the start, and serves the form
(``index.html`` and the scripts next to this file) and the schema. The form
sends the values that the user enters; the host validates them against
``inputs`` with the Python validator, with the messages of
``x-ga4gh-error-message`` (see "Error messages" in
``docs/specification/keywords.md``), and turns valid values into a WES run
request with :func:`ga4gh_io_schema.wes.build_run_request`. Rows that the
user enters for a sample sheet (``x-ga4gh-tabular-schema``) become a file
attached to the request (see :func:`attach_sheets`). It shows the
request; only if it is given the URL of a WES, it also submits it there on
request and shows the run id and state. A bearer token for the WES, if it
needs one, comes from the environment (``WES_TOKEN``, or a file named by
``WES_TOKEN_FILE``; see :func:`read_token`); it is sent to the WES only, over
``https`` only, and never reaches the page. With ``--wes-profile conquest``,
run requests take the form that Conquest needs (see
:func:`load_wes_profile`). With ``--mock-outputs-dir``, it also serves mock
outputs of the seeded workflows (see ``mock_outputs.py``).

Run it with ``python prototype/host/form_host.py`` and open
http://127.0.0.1:8000/.
"""

import argparse
import http.client
import importlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NamedTuple

import jsonschema
import mock_outputs
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012
from sheets import MEDIA_TYPES, Attachment, SheetError, write_sheet

from ga4gh_io_schema.patterns import (
    NOT_UNICODE,
    PatternError,
    ValuesValidator,
    find_lone_surrogates,
    schema_faults,
    search,
)
from ga4gh_io_schema.trs import find_primary_descriptor_path, find_schema_file
from ga4gh_io_schema.validator import VALUES_FORMAT_CHECKER, validate_schema
from ga4gh_io_schema.wes import (
    DEFAULT_ALLOWED_SCHEMES,
    FORBIDDEN_SCHEMES,
    TranslationError,
    build_run_request,
    check_file_value,
    trs_descriptor_url,
)
from ga4gh_io_schema.workflow import check_workflow

HERE = Path(__file__).resolve().parent
#: The schema of the end-to-end demo, the default.
DEMO_SCHEMA = HERE.parents[1] / "examples" / "demo" / "ga4gh-io.schema.json"
#: Directory of the demo scripts, for ``--wes-profile`` only.
DEMO_DIR = DEMO_SCHEMA.parent
#: Files of the form, by URL path: file name and media type.
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/form.css": ("form.css", "text/css; charset=utf-8"),
    "/form.js": ("form.js", "text/javascript; charset=utf-8"),
    "/io-schema-form.js": ("io-schema-form.js", "text/javascript; charset=utf-8"),
    "/outputs.js": ("outputs.js", "text/javascript; charset=utf-8"),
    "/outputs-view.js": ("outputs-view.js", "text/javascript; charset=utf-8"),
    "/tabs.js": ("tabs.js", "text/javascript; charset=utf-8"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
}
#: Largest request body that the host reads, in bytes; also in ``app.js``.
MAX_BODY = 1024 * 1024
#: Largest answer of a TRS or WES that the host reads, in bytes.
MAX_ANSWER = 16 * 1024 * 1024
#: Seconds to wait for a schema from a URL.
TIMEOUT = 30
#: Base URI of an IO schema without an ``$id``, for its local references.
DOCUMENT_URI = "urn:ga4gh-io-schema:form"
#: Applicators whose subschemas apply to the same value.
IN_PLACE = ("not", "if", "then", "else")
IN_PLACE_LISTS = ("allOf", "anyOf", "oneOf")

#: Name of the IO schema file next to the primary descriptor in TRS.
SCHEMA_NAME = "ga4gh-io.schema.json"
#: Error of an empty cell in a required column of a sample sheet.
CELL_REQUIRED = "A value is required."
#: Added to the failure of a WES that got a run request and didn't answer.
OUTCOME_UNKNOWN = "The outcome is unknown: the run may have started."
#: Keywords of the schemas of rows that the host doesn't follow. They could
#: lead to file references, so cells under them are errors.
UNFOLLOWED = ("contains", "unevaluatedItems", "unevaluatedProperties")
#: Error of a request for the schema when no workflow is picked.
PICK_A_WORKFLOW = "Pick a workflow: the host serves no default schema."
#: Names of the host in requests that are accepted, besides its address.
LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})
#: Error of valid values for which the host knows no workflow URL.
NO_WORKFLOW_URL = (
    "The host knows no workflow URL: the schema names neither its TRS tool "
    "version (x-ga4gh-workflow.trs_tool_id and trs_version_id, with --trs-url) "
    "nor its primary descriptor (x-ga4gh-workflow.primary_descriptor_path)."
)

#: Name of the environment variable with the bearer token of the WES, as
#: ``examples/demo/conquest.py`` reads it. The rules for sending it mirror
#: those of ``examples/demo/demo_http.py`` on purpose, without importing
#: it: without ``--wes-profile``, the host imports the standard library and
#: this package only, and runs without the demo scripts.
TOKEN_ENV = "WES_TOKEN"
#: Name of the environment variable with the path of a file that holds the
#: token, e.g., a mounted secret.
TOKEN_FILE_ENV = "WES_TOKEN_FILE"
#: A bearer token as RFC 6750 defines it (``b64token``): nothing that could
#: end the ``Authorization`` header or start another one.
BEARER_TOKEN = re.compile(r"[A-Za-z0-9\-._~+/]+=*")
#: What the token is replaced with where an answer of the WES quotes it.
REDACTED = "[redacted]"

#: Name of the environment variable with the default of ``--wes-profile``.
WES_PROFILE_ENV = "WES_PROFILE"
#: Servers that need another request than the plain WES one, each with the
#: module in ``examples/demo/`` and its function that rewrites the request.
WES_PROFILES = {"conquest": ("conquest", "from_descriptor_url")}

#: Errors with a WES profile: the TRS failed, or the user filled in a sheet.
NO_DESCRIPTOR = (
    "The primary descriptor couldn't be fetched from the TRS, so its source on "
    "GitHub isn't known. Try again."
)
NO_ATTACHMENTS = (
    "Conquest ignores attached files: store the sample sheet where Conquest can "
    "read it, and enter its URL instead of filling in the table."
)

#: Rewrites a run request for a server, by the ``url`` of the primary
#: descriptor in TRS and the path that TRS lists for it; raises ``ValueError``
#: if it can't.
Rewrite = Callable[[Any, Any, str | None], dict[str, Any]]


class Workflow(NamedTuple):
    """A workflow whose form is shown.

    Attributes:
        schema: Its IO schema.
        workflow_url: The ``workflow_url`` of plain run requests, if known.
        source_url: The ``url`` of the primary descriptor in TRS, as listed
            there (untrusted, of any type), or ``None``.
        primary_path: The path of the primary descriptor that TRS lists.
        descriptor_fetched: Whether TRS answered with the primary descriptor.
    """

    schema: dict[str, Any]
    workflow_url: str | None
    source_url: Any = None
    primary_path: str | None = None
    descriptor_fetched: bool = True


#: A subschema with the resolver of its base URI.
Scope = tuple[Any, Any]


def read_token(environ: Mapping[str, str]) -> str | None:
    """Read the bearer token of the WES from the environment.

    The token is the value of ``WES_TOKEN``, or the content of the file that
    ``WES_TOKEN_FILE`` names, without the whitespace around it (a mounted
    secret often ends with a line break). Empty variables count as unset, as
    Docker Compose passes unset ones. No error message shows the token.

    Args:
        environ: The environment, e.g., ``os.environ``.

    Returns:
        The token, or ``None`` if neither variable is set.

    Raises:
        ValueError: If both variables are set, the file can't be read or is
            empty, or the token isn't a bearer token as RFC 6750 defines it.
    """
    value = environ.get(TOKEN_ENV) or ""
    path = environ.get(TOKEN_FILE_ENV) or ""
    if value and path:
        raise ValueError(f"Set {TOKEN_ENV} or {TOKEN_FILE_ENV}, not both.")
    if path:
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            # The reason only (e.g., "No such file or directory"), not a
            # decoder's quote of the content
            reason = exc.strerror if isinstance(exc, OSError) else "not UTF-8"
            raise ValueError(
                f"Can't read the file of {TOKEN_FILE_ENV} ({path}): {reason}"
            ) from None
        if not value:
            raise ValueError(f"The file of {TOKEN_FILE_ENV} is empty.")
    if not value:
        return None
    if not BEARER_TOKEN.fullmatch(value):
        raise ValueError(
            f"The token of {TOKEN_ENV} or {TOKEN_FILE_ENV} isn't a bearer token "
            "(RFC 6750: letters, digits and -._~+/, then any number of =)."
        )
    return value


def _token_allowed(url: str) -> bool:
    """Check that a bearer token may be sent to a URL.

    Args:
        url: URL of the WES API.

    Returns:
        Whether the URL is ``https``, or ``http`` to a loopback name (a WES
        for local tests).
    """
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" or (
        parts.scheme == "http" and parts.hostname in LOOPBACK_NAMES
    )


def redact(text: str, token: str | None) -> str:
    """Replace a token in a text that may quote it.

    Args:
        text: The text, e.g., an error message with an answer of the WES.
        token: The token, if any.

    Returns:
        The text, with every occurrence of the token replaced by
        :data:`REDACTED`.
    """
    return text.replace(token, REDACTED) if token else text


def load_wes_profile(name: str) -> Rewrite:
    """Load the function that rewrites run requests for a server.

    ``conquest`` is a workaround until Conquest runs workflows from TRS URLs
    (anuragxxd/conquest#22, anuragxxd/conquest#23), and can be removed then.
    It shares its logic with ``examples/demo/conquest.py``, which is imported
    here, so that the host needs the demo scripts only with the profile.

    Args:
        name: One of :data:`WES_PROFILES`.

    Returns:
        The function.

    Raises:
        KeyError: If there is no such profile.
    """
    module, function = WES_PROFILES[name]
    if str(DEMO_DIR) not in sys.path:
        sys.path.append(str(DEMO_DIR))
    rewrite: Rewrite = getattr(importlib.import_module(module), function)
    return rewrite


def load_schema(source: str) -> dict[str, Any]:
    """Load an IO schema and validate it against the profile.

    Args:
        source: Path of a schema file, or an ``http(s)`` URL of a schema,
            e.g., the TRS URL of the file ``ga4gh-io.schema.json`` of a tool
            version, which returns a ``FileWrapper`` with the schema in
            ``content``.

    Returns:
        The schema.

    Raises:
        OSError: If the schema can't be read (also ``urllib.error.URLError``).
        ValueError: If the schema isn't JSON or is nested too deeply, or a
            ``FileWrapper`` has no ``content``.
        jsonschema.exceptions.ValidationError: If the schema doesn't comply
            with the profile.
    """
    if source.startswith(("http://", "https://")):
        request = urllib.request.Request(source, headers={"Accept": "application/json"})
        document = _parse_json(_open(request))
        if isinstance(document, dict) and "$schema" not in document:
            content = document.get("content")
            if not isinstance(content, str):
                raise ValueError("The response is no IO schema and no FileWrapper.")
            document = _parse_json(content)
    else:
        document = _parse_json(Path(source).read_text(encoding="utf-8"))
    try:
        validate_schema(document)
    except RecursionError:
        raise ValueError("The schema is nested too deeply.") from None
    return document


def list_workflows(trs_url: str) -> list[dict[str, str]]:
    """List the workflows of a TRS: its tool versions, per descriptor type.

    Args:
        trs_url: Base URL of the TRS API.

    Returns:
        The workflows, each with ``tool_id``, ``version_id``,
        ``descriptor_type`` and the ``name`` of the tool.

    Raises:
        OSError: If the TRS can't be reached or fails (also
            ``urllib.error.HTTPError``).
        ValueError: If the answer isn't a list of tools.
    """
    tools = _fetch_json(urllib.request.Request(f"{trs_url.rstrip('/')}/tools"))
    if not isinstance(tools, list):
        raise ValueError("The TRS answer isn't a list of tools.")
    workflows = []
    try:
        for tool in tools:
            tool_id = tool["id"]
            for version in tool["versions"]:
                for descriptor_type in version.get("descriptor_type") or []:
                    workflows.append(
                        {
                            "tool_id": tool_id,
                            "version_id": version["id"],
                            "descriptor_type": descriptor_type,
                            "name": tool.get("name") or tool_id,
                        }
                    )
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("The TRS answer isn't a list of tools.") from exc
    return workflows


def load_trs_schema(
    trs_url: str, tool_id: str, version_id: str, descriptor_type: str
) -> Workflow:
    """Load the IO schema of a tool version from TRS, as a client does.

    The schema is the file of type ``IO_SCHEMA``, or else the file
    ``ga4gh-io.schema.json`` of type ``OTHER`` in the directory of the
    primary descriptor, as :func:`ga4gh_io_schema.trs.find_schema_file`
    matches them (see "Discovery by clients" in ``docs/adoption/trs.md``).
    Its workflow block must match the tool version, the descriptor type and
    the primary descriptor (``FileWrapper`` with its checksum and content)
    that it was fetched for, where it names them (step 2 of the guide for
    portals and clients, with :func:`ga4gh_io_schema.workflow.check_workflow`);
    a schema whose checksum can't be compared is used unverified.

    Args:
        trs_url: Base URL of the TRS API.
        tool_id: Id of the tool.
        version_id: Id of the tool version.
        descriptor_type: TRS descriptor type, e.g., ``WDL``.

    Returns:
        The schema, valid against the profile; the ``workflow_url`` of
        run requests: the TRS URL of the plain primary descriptor, by the
        path that TRS lists for it, normalised, so that relative imports of
        multi-file workflows resolve to files of the tool version (see
        :func:`ga4gh_io_schema.trs.find_primary_descriptor_path`); and the
        ``url`` that TRS has for the primary descriptor, if any.

    Raises:
        OSError: If the TRS can't be reached or fails (also
            ``urllib.error.HTTPError``).
        ValueError: If an id is empty, ``.`` or ``..``, the tool version
            has no IO schema, or the schema isn't JSON or doesn't match the
            tool version, the descriptor type or the primary descriptor.
        jsonschema.exceptions.ValidationError: If the schema doesn't comply
            with the profile.
    """
    if {tool_id, version_id, descriptor_type} & {"", ".", ".."}:
        raise ValueError("Empty ids and the ids . and .. aren't allowed.")
    version = (
        f"{trs_url.rstrip('/')}/tools/{urllib.parse.quote(tool_id, safe='')}"
        f"/versions/{urllib.parse.quote(version_id, safe='')}"
        f"/{urllib.parse.quote(descriptor_type, safe='')}"
    )
    files = _fetch_json(urllib.request.Request(f"{version}/files"))
    # Entries are matched by file type and normalised path only
    found = find_schema_file(files)
    if found is None:
        raise ValueError(
            "The tool version has no IO schema (one file of type IO_SCHEMA, or "
            f"{SCHEMA_NAME} of type OTHER next to the primary descriptor)."
        )
    path = urllib.parse.quote(found.path, safe="")
    schema = load_schema(f"{version}/descriptor/{path}")
    # The FileWrapper of the primary descriptor, with its checksum
    # A descriptor that can't be fetched leaves the schema unverified
    try:
        descriptor = _fetch_json(urllib.request.Request(f"{version}/descriptor"))
    except (OSError, ValueError):
        descriptor = None
    descriptor = descriptor if isinstance(descriptor, dict) else None
    result = check_workflow(
        schema,
        trs_tool_id=tool_id,
        trs_version_id=version_id,
        descriptor_type=descriptor_type,
        descriptor=descriptor,
    )
    if result.mismatches:
        raise ValueError(result.mismatch_message)
    # Without a primary descriptor (an IO_SCHEMA file needs none), the URL
    # has no path
    primary = find_primary_descriptor_path(files)
    url = trs_descriptor_url(trs_url, tool_id, version_id, descriptor_type, primary)
    source = (descriptor or {}).get("url")
    return Workflow(schema, url, source, primary, descriptor is not None)


def workflow_url(schema: dict[str, Any], trs_url: str | None = None) -> str | None:
    """Find the ``workflow_url`` of the run request for a schema.

    Args:
        schema: IO schema.
        trs_url: Base URL of the TRS API that serves the workflow, if any.

    Returns:
        The TRS URL of the plain primary descriptor (by its path, if the
        workflow block has ``primary_descriptor_path``), if a TRS URL is
        given and the workflow block names the tool version; else the path
        of the primary descriptor, which WES resolves against the files
        attached to the request; else ``None``.

    Raises:
        ValueError: If the TRS URL would have a primary descriptor path with
            empty, ``.`` or ``..`` segments.
    """
    block = schema.get("x-ga4gh-workflow") or {}
    tool_id = block.get("trs_tool_id")
    version_id = block.get("trs_version_id")
    path = block.get("primary_descriptor_path")
    path = path if isinstance(path, str) else None
    if trs_url and isinstance(tool_id, str) and isinstance(version_id, str):
        return trs_descriptor_url(
            trs_url, tool_id, version_id, block["descriptor_type"], path
        )
    return path


def check_values(
    schema: dict[str, Any],
    values: Any,
    allowed_schemes: Iterable[str] = DEFAULT_ALLOWED_SCHEMES,
    url: str | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """Validate input values and turn them into a WES run request.

    Args:
        schema: IO schema, valid against the profile.
        values: Input values from the form.
        allowed_schemes: URI schemes of the deployment's allow-list.
        url: The ``workflow_url`` of the request (see :func:`workflow_url`).

    Returns:
        The run request (``workflow_params``, ``workflow_type``,
        ``workflow_type_version`` and ``workflow_url``) and no errors; or
        ``None`` and the errors, each with the location of the value
        (``pointer``, a JSON Pointer into the values) and its ``message``.
    """
    try:
        errors = validation_errors(schema, values)
    except (Unresolvable, PatternError, TranslationError) as exc:
        return None, [_schema_failure(exc)]
    if errors:
        return None, errors
    if url is None:
        return None, [{"pointer": "", "message": NO_WORKFLOW_URL}]
    try:
        request = build_run_request(
            schema, values, url, allowed_schemes=allowed_schemes
        )
    except TranslationError as exc:
        return None, [{"pointer": exc.pointer, "message": exc.message}]
    return request, []


def build_request(
    schema: dict[str, Any],
    values: Any,
    allowed_schemes: Iterable[str] = DEFAULT_ALLOWED_SCHEMES,
    url: str | None = None,
) -> tuple[dict[str, Any] | None, list[Attachment], list[dict[str, str]]]:
    """Turn input values, with rows of sample sheets, into a run request.

    Args:
        schema: IO schema, valid against the profile.
        values: Input values from the form; a sample sheet is either a file
            reference or its rows (see :func:`attach_sheets`).
        allowed_schemes: URI schemes of the deployment's allow-list.
        url: The ``workflow_url`` of the request (see :func:`workflow_url`).

    Returns:
        The run request, the files to attach to it, and no errors; or
        ``None``, no files, and the errors of the sheets and of the other
        values (see :func:`check_values`).
    """
    allowed = tuple(allowed_schemes)
    if not_unicode := find_lone_surrogates(values):
        # Nothing can be checked on such text, neither in the rows of sheets
        return None, [], [_entry(path, NOT_UNICODE) for path in not_unicode]
    try:
        values, attachments, errors = attach_sheets(schema, values, allowed)
    except (Unresolvable, PatternError, TranslationError) as exc:
        return None, [], [_schema_failure(exc)]
    request, others = check_values(schema, values, allowed, url)
    errors = errors + others
    return (None, [], errors) if errors else (request, attachments, [])


def _schema_failure(exc: Exception) -> dict[str, str]:
    """Describe a schema that values can't be validated against.

    Args:
        exc: An ``Unresolvable`` reference, a ``PatternError``, or the
            ``TranslationError`` for another fault of the schema.

    Returns:
        The error of the request as a whole.
    """
    message = str(exc)
    if isinstance(exc, Unresolvable):
        message = f"The schema references '{exc.ref}', which can't be resolved."
    return {"pointer": "", "message": message}


def attach_sheets(
    schema: dict[str, Any], values: Any, allowed_schemes: Iterable[str]
) -> tuple[Any, list[Attachment], list[dict[str, str]]]:
    """Write the rows of sample sheets to files, and refer to the files.

    A sample sheet is an input that "Writing tabular files" in
    ``docs/specification/keywords.md`` covers (see :func:`_sheet`). Where
    the values have rows (an array) for it, the rows are checked and written,
    and the relative path of the file takes their place. File names come from
    here, never from the schema or the user. Rows anywhere else are left
    as they are, for validation to reject.

    Args:
        schema: IO schema, valid against the profile.
        values: Input values from the form.
        allowed_schemes: URI schemes of the deployment's allow-list.

    Returns:
        The values with paths for rows, the files, and the errors of the
        rows, whose ``pointer`` names the row and the column.

    Raises:
        referencing.exceptions.Unresolvable: If a reference of the schema
            can't be resolved from the schema itself.
        PatternError: If a pattern isn't a valid regular expression.
        TranslationError: If another fault of the schema prevents the check
            of the rows.
    """
    _, registry, inputs = _inputs(schema)
    allowed = [scheme.lower() for scheme in allowed_schemes]
    attachments: list[Attachment] = []
    errors: list[dict[str, str]] = []
    count = 0

    def replace(scope: Scope, value: Any, path: list[str | int]) -> Any:
        nonlocal count
        chain = _references(scope)
        if isinstance(value, dict):
            properties, resolver = _keyword(chain, "properties") or ({}, None)
            return {
                name: replace(_descend(resolver, properties[name]), item, [*path, name])
                if name in properties
                else item
                for name, item in value.items()
            }
        found = _sheet(chain) if isinstance(value, list) else None
        if found is None:
            return value
        hint, media_type = found
        count += 1
        extension, declared = MEDIA_TYPES[media_type]
        name = f"samplesheet{'' if count == 1 else f'-{count}'}.{extension}"
        columns = _columns(hint)
        rows = [_without_empty(row, columns) for row in value]
        failures = _row_errors(hint, registry, rows, allowed)
        if not failures:
            try:
                text = write_sheet(columns, rows, media_type)
                attachments.append(Attachment(name, declared, text))
            except SheetError as exc:
                failures = [(list(at), message) for at, message in exc.errors]
        errors.extend(_entry([*path, *at], message) for at, message in failures)
        return name

    return replace(inputs, values, []), attachments, errors


def _without_empty(row: Any, columns: Collection[str]) -> Any:
    """Leave out the empty cells of a row.

    An empty string, ``null`` and a missing member are the same empty cell
    in the file ("Cells" of "Writing tabular files"), so all count as missing.
    A ``null`` that isn't in a column stays, for the error of the row.

    Args:
        row: The row, or another value, which validation rejects.
        columns: The names of the columns.

    Returns:
        The row without its empty cells.
    """
    if not isinstance(row, dict):
        return row
    return {
        name: cell
        for name, cell in row.items()
        if cell != "" and not (cell is None and name in columns)
    }


def _references(scope: Scope) -> list[Scope]:
    """Follow the ``$ref`` of a schema.

    Args:
        scope: The schema.

    Returns:
        The schema and those that it refers to, one after the other.
    """
    chain: list[Scope] = []
    seen: set[int] = set()
    subschema, resolver = scope
    while isinstance(subschema, dict) and id(subschema) not in seen:
        seen.add(id(subschema))
        chain.append((subschema, resolver))
        if not isinstance(subschema.get("$ref"), str):
            break
        resolved = resolver.lookup(subschema["$ref"])
        subschema, resolver = resolved.contents, resolved.resolver
    return chain


def _keyword(chain: Iterable[Scope], keyword: str) -> Scope | None:
    """Find a keyword in a chain of references.

    Args:
        chain: The schemas (see :func:`_references`).
        keyword: The keyword.

    Returns:
        The value of the first schema that has the keyword, with the
        resolver of that schema, or ``None``.
    """
    for subschema, resolver in chain:
        if keyword in subschema:
            return subschema[keyword], resolver
    return None


def _sheet(chain: Sequence[Scope]) -> tuple[Scope, str] | None:
    """Tell whether an input is a sample sheet that the host can write.

    A CSV or TSV file without compression, whose hint describes the rows as
    an array of objects with named ``properties``, written in place; and
    without ``schemes``, which would rule out the relative path of an
    attachment. The form offers a table for fewer sheets: ``tableOf`` in
    ``form.js`` also needs a control for every column, and an input that
    takes the name of the file. The annotations may come from a part of the
    schema that the profile doesn't check (e.g., a reference into a
    ``default``), so their types are checked here.

    Args:
        chain: The schemas of the input (see :func:`_references`).

    Returns:
        The hint with its resolver, and the media type; or ``None``.
    """
    hint = _keyword(chain, "x-ga4gh-tabular-schema")
    annotation = _keyword(chain, "x-ga4gh-file")
    if hint is None or annotation is None:
        return None
    file, table = annotation[0], hint[0]
    if not isinstance(file, dict) or file.get("kind") != "file":
        return None
    media_type = file.get("mediaType")
    if not isinstance(media_type, str) or media_type not in MEDIA_TYPES:
        return None
    if "compression" in file or "schemes" in file:
        return None
    items = table.get("items") if isinstance(table, dict) else None
    if not isinstance(items, dict) or table.get("type") != "array":
        return None
    names = items.get("properties")
    if items.get("type") != "object" or not isinstance(names, dict):
        return None
    return (hint, media_type) if names and "" not in names else None


def _columns(hint: Scope) -> dict[str, dict[str, Any]]:
    """Collect the columns of a sample sheet.

    Args:
        hint: The hint, with its resolver.

    Returns:
        The schema of each column by its name, in the order of the schema
        document, with only its ``type``, also from behind a ``$ref``.
    """
    items = _descend(hint[1], hint[0]["items"])
    columns = {}
    for name, column in items[0]["properties"].items():
        found = _keyword(_references(_descend(items[1], column)), "type")
        columns[name] = {"type": found[0]} if found else {}
    return columns


def _row_errors(
    hint: Scope, registry: Registry, rows: list[Any], allowed: list[str]
) -> list[tuple[list[str | int], str]]:
    """Check the rows of a sample sheet, as a convenience for the user.

    The rows are validated against the hint, with the messages of
    ``x-ga4gh-error-message``, and the file references in valid cells are
    checked by the rules of "File references in tabular files" in
    ``docs/specification/files.md``: absolute URIs only.

    Args:
        hint: The value of ``x-ga4gh-tabular-schema``, with its resolver.
        registry: Registry with the IO schema.
        rows: The rows, without empty cells.
        allowed: URI schemes of the allow-list, in lowercase.

    Returns:
        The location (row, column) and the message of each failure.

    Raises:
        TranslationError: If a fault of the schema prevents the check.
    """
    validator = ValuesValidator(
        True, registry=registry, format_checker=VALUES_FORMAT_CHECKER
    )
    columns = _descend(hint[1], hint[0]["items"])[0]["properties"]
    # Without duplicates, in order
    errors: dict[tuple[tuple[str | int, ...], str], None] = {}
    with schema_faults(TranslationError):
        failures = sorted(
            validator.descend(rows, hint[0], resolver=hint[1]),
            key=lambda e: list(e.path),
        )
    for error in failures:
        path = tuple(error.path)
        message = error_message(hint, path)
        located = [(path, message or error.message)]
        if message is None and error.validator == "required" and len(path) == 1:
            # At the cells, unless the rows have a message of their own
            missing = [n for n in error.validator_value if n not in error.instance]
            if all(name in columns for name in missing):
                located = [((*path, name), CELL_REQUIRED) for name in missing]
        errors.update(dict.fromkeys(located))
    failed = {path for path, _ in errors}
    sheet_scopes = _applicable([hint], rows, validator)
    for index, row in enumerate(rows):
        row_scopes = _applicable(_children(sheet_scopes, index), row, validator)
        for name, cell in row.items() if isinstance(row, dict) else ():
            if not isinstance(cell, str) or (index, name) in failed:
                continue
            cell_scopes = _applicable(_children(row_scopes, name), cell, validator)
            unfollowed = _unfollowed(sheet_scopes + row_scopes, cell_scopes)
            if unfollowed:
                message = (
                    f"The schema uses '{unfollowed}', which the host doesn't support."
                )
                errors[((index, name), message)] = None
                continue
            annotations = [s.get("x-ga4gh-file") for s, _ in cell_scopes]
            annotations = [item for item in annotations if isinstance(item, dict)]
            if len({item.get("kind") for item in annotations}) > 1:
                message = "File references of different kinds apply to this value."
                errors[((index, name), message)] = None
                continue
            for annotation in annotations:
                # With `schemes`, paths are rejected
                annotation = {"schemes": allowed, **annotation}
                try:
                    check_file_value(annotation, cell, allowed)
                except TranslationError as exc:
                    errors[((index, name), exc.message)] = None
                    break
    return [(list(path), message) for path, message in errors]


def _unfollowed(outer: Iterable[Scope], cell: Iterable[Scope]) -> str | None:
    """Find a keyword that could lead to file references of a cell unseen.

    Args:
        outer: The schemas that apply to the rows and to the row.
        cell: The schemas that apply to the cell.

    Returns:
        ``$dynamicRef``, which the translation of the other values refuses
        too, or one of :data:`UNFOLLOWED` with a schema (not ``true`` or
        ``false``, which name no file reference); else ``None``.
    """
    outer = list(outer)
    for subschema, _ in [*outer, *cell]:
        if "$dynamicRef" in subschema:
            return "$dynamicRef"
    for subschema, _ in outer:
        for keyword in UNFOLLOWED:
            if isinstance(subschema.get(keyword), dict):
                return keyword
    return None


def submit_run(
    wes_url: str,
    request: dict[str, Any],
    token: str | None = None,
    attachments: Iterable[Attachment] = (),
) -> tuple[str, str | None]:
    """Submit a run request to a WES and read the state of the run.

    The request is posted as ``multipart/form-data``, as WES defines it,
    with ``workflow_params`` as JSON text and the attachments as files of
    the field ``workflow_attachment``. With a token, both requests carry ``Authorization: Bearer <token>``, which
    isn't passed on if the WES redirects.

    Args:
        wes_url: Base URL of the WES API, e.g.,
            ``https://wes.example.org/ga4gh/wes/v1``.
        request: The run request.
        token: Bearer token for the WES, if it needs one.
        attachments: The files to attach.

    Returns:
        The run id, and the state of the run, or ``None`` if it can't be
        read (the cause goes to standard error, with the token redacted).

    Raises:
        OSError: If the WES can't be reached, rejects the request (also
            ``urllib.error.HTTPError``) or doesn't answer valid HTTP. If it
            got the request and the answer is missing (e.g., after a
            timeout), the message says that the run may have started.
        ValueError: If the answer isn't JSON or has no ``run_id``, or a
            token would be sent over ``http`` to a host that isn't a
            loopback one.
    """
    # `main` refuses such a setup at the start; this guards other callers
    # (defence in depth)
    if token and not _token_allowed(wes_url):
        raise ValueError("Refusing to send the token over http.")
    base = wes_url.rstrip("/")
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in request.items():
        text = value if isinstance(value, str) else json.dumps(value)
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f'name="{name}"\r\n\r\n{text}\r\n'
        )
    for file in attachments:
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f'name="workflow_attachment"; filename="{file.name}"\r\n'
            f"Content-Type: {file.media_type}\r\n\r\n{file.content}\r\n"
        )
    body = "".join(parts) + f"--{boundary}--\r\n"
    post = urllib.request.Request(
        f"{base}/runs",
        data=body.encode("utf-8"),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        answer = _fetch_json(_authorize(post, token))
    except OSError as exc:
        # Known: other HTTP errors, by which the WES refuses the run, and
        # failures to connect or to send the request (URLError). A gateway
        # sends 502 or 504 if it gets no answer from the WES behind it
        if isinstance(exc, urllib.error.URLError) and getattr(
            exc, "code", None
        ) not in (HTTPStatus.BAD_GATEWAY, HTTPStatus.GATEWAY_TIMEOUT):
            raise
        raise OSError(f"{exc}. {OUTCOME_UNKNOWN}") from exc
    run_id = answer.get("run_id") if isinstance(answer, dict) else None
    if not isinstance(run_id, str):
        raise ValueError("The answer has no run_id.")
    get = urllib.request.Request(
        f"{base}/runs/{urllib.parse.quote(run_id, safe='')}/status"
    )
    try:
        status = _fetch_json(_authorize(get, token))
    except (OSError, ValueError) as exc:
        # The run exists, so it is reported; the cause (e.g., an expired
        # token) goes to the host's output, without the token
        print(
            redact(f"Can't read the state of the run: {exc}", token),
            file=sys.stderr,
        )
        return run_id, None
    state = status.get("state") if isinstance(status, dict) else None
    return run_id, state if isinstance(state, str) else None


def _authorize(
    request: urllib.request.Request, token: str | None
) -> urllib.request.Request:
    """Add a bearer token to a request, if there is one.

    The header is unredirected: ``urllib`` doesn't pass it on to the target
    of a redirect, which may be another host.

    Args:
        request: The request to the WES.
        token: The bearer token, if any.

    Returns:
        The request.
    """
    if token:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return request


def _fetch_json(request: urllib.request.Request) -> Any:
    """Send a request and parse the JSON answer.

    Args:
        request: The request.

    Returns:
        The parsed answer.

    Raises:
        OSError: If the request fails (also ``urllib.error.HTTPError``),
            or the answer isn't valid HTTP (e.g., a bad status line).
        ValueError: If the answer isn't JSON.
    """
    request.add_header("Accept", "application/json")
    return _parse_json(_open(request))


def _parse_json(text: str | bytes) -> Any:
    """Parse a schema file, or a JSON answer of a TRS or WES.

    Args:
        text: The file or answer.

    Returns:
        The parsed document.

    Raises:
        ValueError: If the text isn't JSON, or is nested too deeply to
            parse (``json`` raises ``RecursionError`` then, which isn't a
            ``ValueError``).
    """
    try:
        return json.loads(text)
    except RecursionError:
        raise ValueError("The JSON is nested too deeply.") from None


def _open(request: urllib.request.Request) -> bytes:
    """Send a request and read the body of the answer.

    Args:
        request: The request.

    Returns:
        The body, up to :data:`MAX_ANSWER` bytes.

    Raises:
        OSError: If the request fails (also ``urllib.error.HTTPError``), or
            the answer isn't valid HTTP: ``http.client`` raises neither
            ``OSError`` nor ``ValueError`` then (e.g., ``BadStatusLine``),
            and its message may quote the answer, so callers handle and
            redact it like any other failure.
        ValueError: If the body is larger than :data:`MAX_ANSWER` bytes.
    """
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return _read_answer(response)
    except http.client.HTTPException as exc:
        raise OSError(f"Not a valid HTTP answer: {exc!r}") from None


def _read_answer(response: Any) -> bytes:
    """Read the body of an answer, up to :data:`MAX_ANSWER` bytes.

    Args:
        response: The answer, as ``urllib.request.urlopen`` returns it.

    Returns:
        The body.

    Raises:
        ValueError: If the body is larger than :data:`MAX_ANSWER` bytes.
    """
    data: bytes = response.read(MAX_ANSWER + 1)
    if len(data) > MAX_ANSWER:
        raise ValueError(f"The answer is larger than {MAX_ANSWER} bytes.")
    return data


def validation_errors(schema: dict[str, Any], values: Any) -> list[dict[str, str]]:
    """Validate input values against ``inputs`` of an IO schema.

    Every failure gets the ``x-ga4gh-error-message`` that covers it, given
    once per location, or else the validator's message.

    Args:
        schema: IO schema.
        values: Input values.

    Returns:
        The errors, each with ``pointer`` and ``message``, in the order of
        their locations.

    Raises:
        referencing.exceptions.Unresolvable: If a reference of the schema
            can't be resolved from the schema itself.
        TranslationError: If another fault of the schema prevents the check.
    """
    uri, registry, inputs = _inputs(schema)
    validator = ValuesValidator(
        {"$ref": f"{uri}#/properties/inputs"},
        registry=registry,
        format_checker=VALUES_FORMAT_CHECKER,
    )
    if not_unicode := find_lone_surrogates(values):
        return [_entry(path, NOT_UNICODE) for path in not_unicode]
    with schema_faults(TranslationError):
        failures = sorted(validator.iter_errors(values), key=lambda e: list(e.path))
    errors: list[dict[str, str]] = []
    for error in failures:
        path = list(error.absolute_path)
        message = error_message(inputs, path) or error.message
        entry = _entry(path, message)
        if entry not in errors:
            errors.append(entry)
    return errors


def _inputs(schema: dict[str, Any]) -> tuple[str, Registry, Scope]:
    """Prepare the ``inputs`` of an IO schema for validation.

    Args:
        schema: IO schema.

    Returns:
        The URI of the schema, a registry with the schema, and ``inputs``
        with its resolver.
    """
    uri = schema["$id"] if isinstance(schema.get("$id"), str) else DOCUMENT_URI
    registry: Registry = Registry().with_resource(
        uri, DRAFT202012.create_resource(schema)
    )
    resolver = registry.resolver(base_uri=uri)
    return uri, registry, _descend(resolver, schema["properties"]["inputs"])


def _entry(path: Sequence[str | int], message: str) -> dict[str, str]:
    """Describe an error for the page.

    Args:
        path: Location of the value in the input values.
        message: The message.

    Returns:
        The ``pointer`` (a JSON Pointer) and the ``message``.
    """
    return {"pointer": TranslationError(message, path).pointer, "message": message}


def error_message(inputs: Scope, path: Sequence[str | int]) -> str | None:
    """Find the ``x-ga4gh-error-message`` for a location in the values.

    The message is that of the outermost schema that applies to the value at
    the location: the schemas are searched breadth-first, from the schemas
    of the location through ``$ref`` and the in-place applicators. This
    proof of concept follows every branch of the applicators, not only
    those on the evaluation path of the failure.

    Args:
        inputs: The schema of ``inputs``, with its resolver.
        path: Location of the value: keys of objects, indexes of arrays.

    Returns:
        The message, or ``None`` if no schema at the location has one.
    """
    scopes = _in_place([inputs])
    for key in path:
        scopes = _in_place(_children(scopes, key))
    for subschema, _ in scopes:
        message = subschema.get("x-ga4gh-error-message")
        if isinstance(message, str):
            return message
    return None


def _descend(resolver: Any, subschema: Any) -> Scope:
    """Enter a subschema, which may set its own base URI with ``$id``.

    Args:
        resolver: Resolver of the enclosing schema.
        subschema: The subschema.

    Returns:
        The subschema with its resolver.
    """
    if isinstance(subschema, dict) and isinstance(subschema.get("$id"), str):
        resource = DRAFT202012.create_resource(subschema)
        return subschema, resolver.in_subresource(resource)
    return subschema, resolver


def _applicable(
    scopes: Iterable[Scope], value: Any, validator: ValuesValidator
) -> list[Scope]:
    """Collect the schemas that apply to a value, as the translation does.

    Unlike :func:`_in_place`, only the branches of ``anyOf`` and ``oneOf``
    that the value is valid against, ``then`` or ``else`` by the result of
    ``if``, and the ``dependentSchemas`` of members that the value has; never
    ``not``. ``ga4gh_io_schema.wes`` applies file references of the other
    values by the same rules.

    Args:
        scopes: The schemas of the location.
        value: The value.
        validator: Validator for the subschemas.

    Returns:
        The schemas, outermost first.

    Raises:
        TranslationError: If a fault of the schema prevents a check of the
            value.
    """

    def valid(subschema: Any, resolver: Any) -> bool:
        with schema_faults(TranslationError):
            return not any(validator.descend(value, subschema, resolver=resolver))

    found: list[Scope] = []
    seen: set[int] = set()
    queue = deque(scopes)
    while queue:
        subschema, resolver = queue.popleft()
        if not isinstance(subschema, dict) or id(subschema) in seen:
            continue
        seen.add(id(subschema))
        found.append((subschema, resolver))
        if isinstance(subschema.get("$ref"), str):
            resolved = resolver.lookup(subschema["$ref"])
            queue.append((resolved.contents, resolved.resolver))
        branches = list(subschema.get("allOf") or ())
        for keyword in ("anyOf", "oneOf"):
            options = subschema.get(keyword) or ()
            branches += [item for item in options if valid(item, resolver)]
        if "if" in subschema:
            holds = valid(subschema["if"], resolver)
            branches += [subschema["if"]] if holds else []
            branches.append(subschema.get("then" if holds else "else"))
        if isinstance(value, dict):
            dependent = subschema.get("dependentSchemas") or {}
            branches += [item for name, item in dependent.items() if name in value]
        queue.extend(_descend(resolver, item) for item in branches)
    return found


def _in_place(scopes: Iterable[Scope]) -> list[Scope]:
    """Collect the schemas that apply to the value at one location.

    Args:
        scopes: The schemas of the location.

    Returns:
        These schemas and those that they apply to the same value, outermost
        first.
    """
    found: list[Scope] = []
    seen: set[int] = set()
    queue = deque(scopes)
    while queue:
        subschema, resolver = queue.popleft()
        if not isinstance(subschema, dict) or id(subschema) in seen:
            continue
        seen.add(id(subschema))
        found.append((subschema, resolver))
        if isinstance(subschema.get("$ref"), str):
            resolved = resolver.lookup(subschema["$ref"])
            queue.append((resolved.contents, resolved.resolver))
        for keyword in IN_PLACE:
            if keyword in subschema:
                queue.append(_descend(resolver, subschema[keyword]))
        for keyword in IN_PLACE_LISTS:
            for item in subschema.get(keyword) or ():
                queue.append(_descend(resolver, item))
        for item in (subschema.get("dependentSchemas") or {}).values():
            queue.append(_descend(resolver, item))
    return found


def _children(scopes: Iterable[Scope], key: str | int) -> list[Scope]:
    """Collect the schemas of a member of an object or an item of an array.

    Args:
        scopes: The schemas of the object or array.
        key: Key of the member, or index of the item.

    Returns:
        The schemas of the member or item.
    """
    children: list[Scope] = []
    for subschema, resolver in scopes:
        if isinstance(key, int):
            prefix = subschema.get("prefixItems") or []
            if key < len(prefix):
                children.append(_descend(resolver, prefix[key]))
            elif "items" in subschema:
                children.append(_descend(resolver, subschema["items"]))
            continue
        properties = subschema.get("properties") or {}
        patterns = [
            item
            for pattern, item in (subschema.get("patternProperties") or {}).items()
            if search(pattern, key)
        ]
        if key in properties:
            children.append(_descend(resolver, properties[key]))
        children.extend(_descend(resolver, item) for item in patterns)
        if (
            key not in properties
            and not patterns
            and "additionalProperties" in subschema
        ):
            children.append(_descend(resolver, subschema["additionalProperties"]))
    return children


def _shown(request: Any, attachments: Sequence[Attachment]) -> dict[str, Any]:
    """Describe a run request for the page.

    Args:
        request: The run request.
        attachments: The files to attach to it.

    Returns:
        The ``run_request`` and, if there are any, the ``attachments``.
    """
    body: dict[str, Any] = {"run_request": request}
    if attachments:
        body["attachments"] = [file.to_json() for file in attachments]
    return body


class FormHost(ThreadingHTTPServer):
    """HTTP server of the form, for a default IO schema or those of a TRS.

    Attributes:
        schema: The default IO schema, if any.
        allowed_schemes: URI schemes of the deployment's allow-list.
        workflow_url: The ``workflow_url`` of run requests for the default
            schema.
        wes_url: Base URL of the WES API to submit runs to, if any.
        trs_url: Base URL of the TRS API to pick workflows from, if any;
            their schemas are loaded again for each request, so changes in
            the TRS show at once.
        wes_token: Bearer token for the WES, if it needs one; sent to the
            WES only, and redacted from the answers of the WES that the
            host passes on to the page.
        mock_outputs_dir: Directory whose subdirectories are workflows with
            mock outputs, if any; read again for each request.
        wes_profile: The server that run requests are rewritten for, if any
            (see :func:`load_wes_profile`).
        rewrite: The function that rewrites them, if any.
    """

    def __init__(
        self,
        address: tuple[str, int],
        schema: dict[str, Any] | None,
        allowed_schemes: Iterable[str] = DEFAULT_ALLOWED_SCHEMES,
        workflow_url: str | None = None,
        wes_url: str | None = None,
        trs_url: str | None = None,
        wes_token: str | None = None,
        mock_outputs_dir: Path | None = None,
        wes_profile: str | None = None,
    ) -> None:
        """Bind the server.

        Args:
            address: Host and port; port 0 picks a free one.
            schema: The default IO schema, valid against the profile; with
                ``trs_url``, it may be ``None``.
            allowed_schemes: URI schemes of the deployment's allow-list.
            workflow_url: The ``workflow_url`` of run requests for the
                default schema.
            wes_url: Base URL of the WES API to submit runs to; without it,
                nothing is sent.
            trs_url: Base URL of a TRS API whose workflows users can pick.
            wes_token: Bearer token for the WES (see :func:`read_token`).
            mock_outputs_dir: Directory whose subdirectories are workflows
                with mock outputs; without it, no workflow has any.
            wes_profile: The server to rewrite run requests for, one of
                :data:`WES_PROFILES`; without it, they are plain WES requests.
        """
        self.wes_profile = wes_profile
        self.rewrite = load_wes_profile(wes_profile) if wes_profile else None
        super().__init__(address, FormHandler)
        self.schema = schema
        self.allowed_schemes = tuple(allowed_schemes)
        self.workflow_url = workflow_url
        self.wes_url = wes_url
        self.trs_url = trs_url
        self.wes_token = wes_token
        self.mock_outputs_dir = mock_outputs_dir


class FormHandler(BaseHTTPRequestHandler):
    """Requests to the host: the form, the schema, the values and runs."""

    server: FormHost

    def do_GET(self) -> None:  # noqa: N802 - name defined by http.server
        """Serve a file of the form, the schema or the configuration.

        ``/api/schema`` is the schema: of the workflow picked in the TRS
        with the query ``tool``, ``version`` and ``type``, or else the
        default one. ``/api/config`` says whether runs can be submitted to a
        WES (``{"wes": true}``) and whether a token is sent with them
        (``wes_token``, a boolean, never the token) and, with a TRS, lists
        its ``workflows`` (see :func:`list_workflows`), or gives
        ``trs_error``. ``/api/outputs`` and ``/api/outputs/file`` are the
        mock outputs of a workflow (see :meth:`_mock_outputs` and
        :meth:`_mock_file`).
        """
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/api/") and not self._same_origin():
            self._send_json(HTTPStatus.FORBIDDEN, {"msg": "Foreign host or origin"})
        elif path == "/api/schema":
            selected = self._selected()
            if selected is not None:
                self._send_json(HTTPStatus.OK, selected.schema)
        elif path == "/api/config":
            self._send_json(HTTPStatus.OK, self._config())
        elif path == "/api/outputs":
            self._mock_outputs()
        elif path == "/api/outputs/file":
            self._mock_file()
        elif path in STATIC:
            name, media_type = STATIC[path]
            self._send(HTTPStatus.OK, media_type, (HERE / name).read_bytes())
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"msg": "Not found"})

    def do_HEAD(self) -> None:  # noqa: N802 - name defined by http.server
        """Answer as for GET, without the body (see :meth:`_send`)."""
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802 - name defined by http.server
        """Turn the values of the form into a run request, or submit it.

        ``/api/params`` responds with ``{"run_request": …}``, and with
        ``attachments`` (``name``, ``media_type`` and ``content`` of each
        file) if the values have rows for a sample sheet; with a WES profile,
        the request is that for the server (see :func:`load_wes_profile`), or
        an error like that of invalid values (502 if TRS didn't answer with
        the primary descriptor). ``/api/runs`` also
        submits the request to the WES and responds with
        ``{"run_request": …, "run_id": …, "state": …}``. Invalid values get
        status 400 and ``{"errors": [{"pointer": …, "message": …}]}``;
        ``/api/runs`` without a WES gets 404, and a failure of the WES 502,
        each with a request-level error. Only JSON bodies (``Content-Type:
        application/json``) are taken, from a page served by the host under a
        loopback name or its own address (``Host``, ``Origin``): other web
        pages that the user opens can't make the host submit runs (no CSRF,
        no DNS rebinding).
        """
        path = urllib.parse.urlsplit(self.path).path
        if path not in ("/api/params", "/api/runs"):
            self._send_json(HTTPStatus.NOT_FOUND, {"msg": "Not found"})
            return
        header = self.headers.get("Content-Length") or "0"
        if not (header.isascii() and header.isdigit()):
            self._send_json(HTTPStatus.BAD_REQUEST, {"msg": "Bad Content-Length"})
            self.close_connection = True
            return
        length = int(header)
        if length > MAX_BODY:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"msg": "Too large"})
            self.close_connection = True
            return
        media_type = (self.headers.get("Content-Type") or "").split(";")[0]
        if media_type.strip().lower() != "application/json":
            self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"msg": "Not JSON"})
            self.close_connection = True
            return
        if not self._same_origin():
            self._send_json(HTTPStatus.FORBIDDEN, {"msg": "Foreign host or origin"})
            self.close_connection = True
            return
        try:
            values = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            errors = [{"pointer": "", "message": "The values aren't JSON."}]
            self._send_json(HTTPStatus.BAD_REQUEST, {"errors": errors})
            return
        selected = self._selected()
        if selected is None:
            return
        try:
            request, attachments, errors = build_request(
                selected.schema,
                values,
                self.server.allowed_schemes,
                selected.workflow_url,
            )
        except RecursionError:
            attachments = []
            errors = [{"pointer": "", "message": "The values are nested too deeply."}]
        if self.server.rewrite is not None and not errors:
            if not selected.descriptor_fetched:
                error = {"pointer": "", "message": NO_DESCRIPTOR}
                self._send_json(HTTPStatus.BAD_GATEWAY, {"errors": [error]})
                return
            try:
                if attachments:
                    raise ValueError(NO_ATTACHMENTS)
                request = self.server.rewrite(
                    request, selected.source_url, selected.primary_path
                )
            except ValueError as exc:
                # No request that the server could run
                errors = [{"pointer": "", "message": str(exc)}]
        if errors:
            self._send_json(HTTPStatus.BAD_REQUEST, {"errors": errors})
        elif path == "/api/params":
            self._send_json(HTTPStatus.OK, _shown(request, attachments))
        else:
            self._submit(request, attachments)

    def _config(self) -> dict[str, Any]:
        """Build the configuration for the page.

        Returns:
            Whether a WES is configured, whether a token is sent to it and,
            with a TRS, its workflows.
        """
        config: dict[str, Any] = {
            "wes": self.server.wes_url is not None,
            "wes_token": bool(self.server.wes_url and self.server.wes_token),
        }
        trs_url = self.server.trs_url
        if trs_url is not None:
            try:
                config["workflows"] = list_workflows(trs_url)
            except (OSError, ValueError) as exc:
                config["workflows"] = []
                config["trs_error"] = f"Can't list the workflows of {trs_url}: {exc}"
        return config

    def _selected(self) -> Workflow | None:
        """Find the schema of a request, or send an error.

        Returns:
            The workflow picked in the TRS (query ``tool``, ``version`` and
            ``type``), or else that of the default schema; ``None`` if there
            is none, after sending 404, or if the workflow can't be loaded,
            after sending 502.
        """
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        keys = ("tool", "version", "type")
        trs_url = self.server.trs_url
        if trs_url is not None and all(key in query for key in keys):
            key = (query["tool"][0], query["version"][0], query["type"][0])
            try:
                return load_trs_schema(trs_url, *key)
            except jsonschema.exceptions.ValidationError as exc:
                # The message and where, not the validator's dump of the
                # meta-schema
                message = (
                    f"Can't load the workflow from {trs_url}: the schema doesn't "
                    f"comply with the profile: {exc.message} (at {exc.json_path})"
                )
                error = {"pointer": "", "message": message}
                self._send_json(HTTPStatus.BAD_GATEWAY, {"errors": [error]})
                return None
            except (OSError, ValueError) as exc:
                message = f"Can't load the workflow from {trs_url}: {exc}"
                error = {"pointer": "", "message": message}
                self._send_json(HTTPStatus.BAD_GATEWAY, {"errors": [error]})
                return None
        if self.server.schema is None:
            error = {"pointer": "", "message": PICK_A_WORKFLOW}
            self._send_json(HTTPStatus.NOT_FOUND, {"errors": [error]})
            return None
        return Workflow(self.server.schema, self.server.workflow_url)

    def _mock_outputs(self) -> None:
        """Serve the schema of a workflow and its mock outputs.

        The workflow is picked as for ``/api/schema``; the body is that of
        :func:`mock_outputs.describe`, with the files at ``/api/outputs/file``.
        """
        selected = self._selected()
        if selected is None:
            return
        root = self.server.mock_outputs_dir
        file_url = f"http://{self.headers.get('Host')}/api/outputs/file"
        try:
            body = mock_outputs.describe(root, selected.schema, file_url)
        except mock_outputs.FAILURES as exc:
            self._mock_failure(exc)
            return
        self._send_json(HTTPStatus.OK, body)

    def _mock_file(self) -> None:
        """Serve a listed mock output file (see :func:`mock_outputs.find_file`).

        With ``max_bytes`` in the query, a larger file gets 413; with
        ``max_pixels``, so does an image with more pixels, and any file that
        isn't PNG or JPEG. A file over ``max_bytes`` isn't read, nor is any
        file for HEAD, which ``max_pixels`` therefore doesn't affect.
        """
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        try:
            found = mock_outputs.find_file(self.server.mock_outputs_dir, query)
            if found is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"msg": "Not found"})
                return
            media_type, file, headers = found
            limits: dict[str, int | None] = {"max_bytes": None, "max_pixels": None}
            for name in limits.keys() & query.keys():
                if not re.fullmatch("[0-9]{1,15}", query[name]):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"msg": f"Wrong {name}"})
                    return
                limits[name] = int(query[name])
            content = self.command != "HEAD"
            loaded = mock_outputs.load(file, limits["max_bytes"], content=content)
        except mock_outputs.FAILURES as exc:
            self._mock_failure(exc)
            return
        if loaded is None:
            status = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
            self._send_json(status, {"msg": "The file is too large"})
            return
        size, data = loaded
        if content and limits["max_pixels"] is not None:
            # Of the bytes that are sent, not of an earlier state of the file
            count = mock_outputs.pixels(data)
            if count is None or count > limits["max_pixels"]:
                message = "The image has too many pixels, or isn't PNG or JPEG"
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"msg": message})
                return
        self._send(HTTPStatus.OK, media_type, data, headers, size=size)

    def _mock_failure(self, exc: Exception) -> None:
        """Send the error of mock outputs that can't be read.

        Args:
            exc: The failure.
        """
        error = {"pointer": "", "message": f"Can't read the mock outputs: {exc}"}
        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"errors": [error]})

    def _same_origin(self) -> bool:
        """Check that a request comes from a page of the host itself.

        Returns:
            Whether the ``Host`` header names the host by a loopback name or
            its own address, and the ``Origin`` header, if any, is the same.
        """
        host = self.headers.get("Host") or ""
        name = urllib.parse.urlsplit(f"//{host}").hostname or ""
        bound = str(self.server.server_address[0])
        if name not in LOOPBACK_NAMES and name != bound:
            return False
        origin = self.headers.get("Origin")
        return origin is None or urllib.parse.urlsplit(origin).netloc == host

    def _submit(self, request: Any, attachments: Sequence[Attachment]) -> None:
        """Submit a run request to the WES, if there is one, and respond.

        What the WES answers (the run id, the state, the reason of a
        failure) goes to the page with the token redacted, in case the WES
        quotes it.

        Args:
            request: The run request.
            attachments: The files to attach to it.
        """
        wes_url = self.server.wes_url
        token = self.server.wes_token
        if wes_url is None:
            error = {"pointer": "", "message": "No WES is configured."}
            self._send_json(HTTPStatus.NOT_FOUND, {"errors": [error]})
            return
        try:
            run_id, state = submit_run(wes_url, request, token, attachments)
        except (OSError, ValueError) as exc:
            message = redact(f"The WES at {wes_url} failed: {exc}", token)
            error = {"pointer": "", "message": message}
            self._send_json(HTTPStatus.BAD_GATEWAY, {"errors": [error]})
            return
        body = {
            **_shown(request, attachments),
            "run_id": redact(run_id, token),
            "state": None if state is None else redact(state, token),
        }
        self._send_json(HTTPStatus.OK, body)

    def _send_json(self, status: HTTPStatus, body: Any) -> None:
        """Send a JSON response.

        Args:
            status: HTTP status.
            body: The JSON body.
        """
        data = json.dumps(body, indent=2).encode("utf-8")
        self._send(status, "application/json", data)

    def _send(
        self,
        status: HTTPStatus,
        media_type: str,
        data: bytes,
        headers: Mapping[str, str] | None = None,
        *,
        size: int | None = None,
    ) -> None:
        """Send a response, with headers that keep the page to its own files.

        The answer to a HEAD request has the same headers and no body.

        Args:
            status: HTTP status.
            media_type: Value of ``Content-Type``.
            data: The body.
            headers: Further headers, or other values for the default ones.
            size: The size of the body, for HEAD without ``data``.
        """
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(data) if size is None else size))
        defaults = {
            "Content-Security-Policy": "default-src 'self'",
            "X-Content-Type-Options": "nosniff",
        }
        for name, value in {**defaults, **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)


def _parser() -> argparse.ArgumentParser:
    """Build the parser of the command-line arguments.

    Returns:
        The parser.
    """
    parser = argparse.ArgumentParser(
        description="Serve a form for an IO schema (a proof of concept)."
    )
    parser.add_argument(
        "--schema",
        help="path or http(s) URL of the default IO schema, e.g., its TRS URL "
        "(default: none with --trs-url, where users pick workflows in the TRS; "
        "else the schema of the end-to-end demo)",
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="address to bind (default: 127.0.0.1)"
    )
    parser.add_argument(
        "--port", type=int, default=8000, help="port to bind (default: 8000)"
    )
    parser.add_argument(
        "--allow-scheme",
        action="append",
        dest="allowed_schemes",
        metavar="SCHEME",
        help="URI scheme that file references may use (repeatable; "
        f"default: {', '.join(DEFAULT_ALLOWED_SCHEMES)})",
    )
    parser.add_argument(
        "--trs-url",
        type=_http_url,
        help="base URL of a TRS API, e.g., http://127.0.0.1:8080/ga4gh/trs/v2: "
        "users pick its workflows, and run requests name the workflow by its "
        "TRS URL (default: no TRS; the workflow_url of the default schema is "
        "the path of its primary descriptor)",
    )
    parser.add_argument(
        "--wes-url",
        type=_optional_http_url,
        help="base URL of a WES API to submit runs to, e.g., "
        "http://127.0.0.1:8081/ga4gh/wes/v1 (default, or if empty: none; run "
        "requests are shown, not sent)",
    )
    parser.add_argument(
        "--wes-profile",
        type=_wes_profile,
        default=os.environ.get(WES_PROFILE_ENV, ""),
        metavar="PROFILE",
        help="build run requests for a server that doesn't fetch workflows from "
        f"TRS: {', '.join(WES_PROFILES)} (a workaround; needs --trs-url and no "
        "--schema, and workflows whose descriptor has a GitHub URL at a commit "
        f"in the TRS; default: the environment variable {WES_PROFILE_ENV}, or, "
        "if that is empty too, none: plain WES requests)",
    )
    parser.add_argument(
        "--mock-outputs-dir",
        type=Path,
        metavar="DIR",
        help="directory whose subdirectories are workflows, e.g., "
        "examples/workflows: serve the mock outputs that they have "
        "(mock-outputs.json and the files that it lists in mock-outputs/), "
        "read again on every request (default: none)",
    )
    # No option for the token itself: arguments show up in process lists
    parser.epilog = (
        f"A bearer token for the WES, if it needs one, is read from the "
        f"environment variable {TOKEN_ENV}, or from the file that "
        f"{TOKEN_FILE_ENV} names; it is sent to the WES only, over https only "
        "(or http to localhost)."
    )
    return parser


def _http_url(value: str) -> str:
    """Check that an argument is an ``http(s)`` URL.

    Args:
        value: The argument.

    Returns:
        The URL.

    Raises:
        argparse.ArgumentTypeError: If it isn't an ``http(s)`` URL, or has
            user information (e.g., a password), a query or a fragment
            (which may hold a token), which the host's error messages would
            show in the browser. No message repeats the value.
    """
    try:
        parts = urllib.parse.urlsplit(value)
        _ = parts.port  # raises a ValueError if it isn't a port number
    except ValueError:
        # argparse would show the value with a ValueError
        raise argparse.ArgumentTypeError("not an http(s) URL") from None
    if "@" in value:
        # Not repeated: it may hold a password. Anywhere in the value, as a
        # password with a slash in it ends the host part early
        raise argparse.ArgumentTypeError(
            "URLs with user information (user@ or user:password@) aren't accepted"
        )
    if "?" in value or "#" in value:
        # Not repeated either: the query may hold a token. A base URL has no
        # use for it, as the host appends paths to it. The raw value is
        # checked, so that an empty query or fragment is refused too
        raise argparse.ArgumentTypeError(
            "base URLs with a query or a fragment (?… or #…) aren't accepted"
        )
    if (
        parts.scheme not in ("http", "https")
        or not re.fullmatch(r"[\w.:-]+", parts.hostname or "")
        # Also control characters, which a terminal would act on
        or " " in value
        or not value.isprintable()
    ):
        # Not repeated either: it may be a token pasted by mistake
        raise argparse.ArgumentTypeError(
            "not an http(s) URL (http://... or https://...)"
        )
    return value


def _optional_http_url(value: str) -> str | None:
    """Check that an argument is empty or an ``http(s)`` URL.

    Args:
        value: The argument.

    Returns:
        The URL, or ``None`` if the argument is empty.
    """
    return _http_url(value) if value else None


def _wes_profile(value: str) -> str | None:
    """Check that an argument is empty or a WES profile.

    Args:
        value: The argument.

    Returns:
        The profile, or ``None`` if the argument is empty.

    Raises:
        argparse.ArgumentTypeError: If there is no such profile.
    """
    if value and value not in WES_PROFILES:
        raise argparse.ArgumentTypeError(
            f"no WES profile {value!r}: use {', '.join(WES_PROFILES)}"
        )
    return value or None


def main(argv: Sequence[str] | None = None) -> int:
    """Start the host and serve until interrupted.

    Args:
        argv: Command-line arguments; by default, those of the process.

    Returns:
        Exit status: 0 when interrupted, 1 if the schema can't be used.
    """
    parser = _parser()
    args = parser.parse_args(argv)
    schemes = args.allowed_schemes or list(DEFAULT_ALLOWED_SCHEMES)
    forbidden = sorted({scheme.lower() for scheme in schemes} & FORBIDDEN_SCHEMES)
    if forbidden:
        parser.error(f"these schemes can't be allowed: {', '.join(forbidden)}")
    try:
        token = read_token(os.environ)
    except ValueError as exc:
        parser.error(str(exc))
    if token and not args.wes_url:
        print(
            f"{TOKEN_ENV} or {TOKEN_FILE_ENV} is set, but no WES: the token "
            "isn't used.",
            file=sys.stderr,
        )
        token = None
    if token and not _token_allowed(args.wes_url):
        parser.error(
            f"the token of {TOKEN_ENV} or {TOKEN_FILE_ENV} is sent over https "
            "only (or http to localhost): give an https --wes-url"
        )
    if args.wes_profile and (args.schema is not None or args.trs_url is None):
        parser.error(
            f"--wes-profile (or {WES_PROFILE_ENV}) needs --trs-url and no --schema: "
            "it takes the source of the workflow from the entry picked in the TRS"
        )
    schema = url = None
    if args.schema is not None or args.trs_url is None:
        source = args.schema or str(DEMO_SCHEMA)
        try:
            schema = load_schema(source)
            url = workflow_url(schema, args.trs_url)
        except (OSError, ValueError, jsonschema.exceptions.ValidationError) as exc:
            print(f"Can't use the schema {source}: {exc}", file=sys.stderr)
            return 1
        if args.wes_url and not (url or "").startswith(("http://", "https://")):
            parser.error(
                "--wes-url needs a workflow URL that a WES can fetch: give "
                "--trs-url and a schema that names its TRS tool version"
            )
    server = FormHost(
        (args.host, args.port),
        schema,
        schemes,
        url,
        args.wes_url,
        args.trs_url,
        token,
        args.mock_outputs_dir,
        args.wes_profile,
    )
    # The bound address, which `server_address` is set to as well; typeshed
    # types `server_address` with bytes, which f-strings would print as b'...'
    host, port = server.socket.getsockname()[:2]
    print(f"Serving the form on http://{host}:{port}/ (Ctrl+C stops)")
    if args.trs_url:
        print(f"  Workflows are picked from {args.trs_url}")
    if schema is not None:
        print(f"  Default schema: {schema.get('title', '(no title)')}")
        print(f"  workflow URL: {url}")
    if args.wes_url:
        print(f"  Run requests are sent to {args.wes_url} on request.")
        if token:
            print(f"  ... with an access token from {TOKEN_ENV} or {TOKEN_FILE_ENV}.")
    else:
        print("  No WES configured: run requests are shown, not sent.")
    if args.wes_profile:
        print(f"  Run requests are built for the WES profile {args.wes_profile}.")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover - run as a script
    sys.exit(main())
