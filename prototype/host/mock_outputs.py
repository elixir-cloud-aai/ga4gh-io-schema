# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Mock outputs of the seeded workflows, for the host of the form.

The testbed runs no workflow. A seeded workflow can have, next to its IO
schema, files that stand in for those of a run (``mock-outputs/``) and the
normalised outputs object of that run (``mock-outputs.json``), whose URIs
start with :data:`BASE_URI`. This module finds them below one directory (e.g.,
``examples/workflows``), gives the object with the URLs of the host, and
reads the files that the object lists, and no others. Everything is read
again on each request, so that edits show without a restart.
"""

import json
import os
import re
import struct
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlencode

#: What the URIs of the object start with: the output directory of the made-up
#: run, which ``mock-outputs/`` stands in for.
BASE_URI = "https://mock-run.example.org/outputs/"
#: The IO schema, the object and the directory of the files of a workflow.
SCHEMA_NAME = "ga4gh-io.schema.json"
OBJECT_NAME = "mock-outputs.json"
FILES_NAME = "mock-outputs"
#: Media types by file extension; other files are only bytes.
MEDIA_TYPES = {
    ".csv": "text/csv; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".tsv": "text/tab-separated-values; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}
OTHER_MEDIA_TYPE = "application/octet-stream"
#: Policy for the files, whatever their type: opened on their own, they get an
#: opaque origin, run no scripts and load nothing (see "HTML outputs" in
#: ``docs/security.md``).
FILE_POLICY = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"

#: Characters that no segment of a listed path can have.
_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f-\x9f\\/]")
#: Characters that change the direction of text, so that a name can seem to
#: have another extension; also in ``outputs.js``.
_DIRECTION = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_BAD_ESCAPE = re.compile(r"%(?![0-9A-Fa-f]{2})")

#: The signature of a PNG file and the start of its first chunk, the header.
_PNG_START = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
#: Markers of JPEG segments: frame headers, which hold the size of the image,
#: and what can come before them (tables, application data, comments).
_JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_JPEG_SEGMENTS = frozenset({0xC4, 0xCC, 0xDB, 0xDD, 0xFE, *range(0xE0, 0xF0)})
#: Segments and fill bytes to read before the frame header: files have a few
#: dozen at most, and reading millions would keep the host busy.
_JPEG_MAX_STEPS = 1000
#: Scans of a JPEG file: progressive ones have about ten. Decoders go over the
#: whole image for each, so that thousands would keep the browser busy.
_JPEG_MAX_SCANS = 100

#: What reading mock outputs can raise: files that can't be read or aren't
#: valid, or JSON nested too deeply.
FAILURES = (OSError, ValueError, RecursionError)

#: Tool id, version id and descriptor type of a workflow, and their names in
#: the query of a request.
Key = tuple[str, str, str]
KEY_NAMES = ("tool", "version", "type")


def describe(root: Path | None, schema: dict[str, Any], file_url: str) -> Any:
    """Describe the outputs of a workflow and its mock outputs, for the page.

    Args:
        root: The directory whose subdirectories are workflows, if any.
        schema: The IO schema of the workflow, valid against the profile.
        file_url: The URL that serves files (see :func:`find_file`), without
            a query.

    Returns:
        The ``schema``, so that the page reads the outputs by the schema they
        came with, and ``mock_outputs``, the normalised outputs object with
        URLs that serve the files, or ``None`` if there is none.

    Raises:
        OSError, ValueError, RecursionError: If the mock outputs can't be read
            or aren't valid (:data:`FAILURES`).
    """
    key = workflow_key(schema)
    found = None if root is None or key is None else load_object(root, key)
    outputs = None
    if key is not None and found is not None:
        ids = dict(zip(KEY_NAMES, key, strict=True))
        outputs = with_urls(
            found[1], lambda path: f"{file_url}?{urlencode({**ids, 'path': path})}"
        )
    return {"schema": schema, "mock_outputs": outputs}


def find_file(
    root: Path | None, query: Mapping[str, str]
) -> tuple[str, Path, dict[str, str]] | None:
    """Find the file that a request names, if the mock outputs list it.

    Args:
        root: The directory whose subdirectories are workflows, if any.
        query: The query of the request: ``tool``, ``version`` and ``type`` of
            the workflow, the ``path`` of the file and, to get it as an
            attachment, ``download`` with the value ``1``.

    Returns:
        The media type, the file (see :func:`load`) and further headers of
        the response, or ``None`` if no such file is listed. Files are
        untrusted: all have :data:`FILE_POLICY`.

    Raises:
        OSError, ValueError, RecursionError: If the mock outputs can't be read
            or aren't valid (:data:`FAILURES`).
    """
    if root is None or not set(KEY_NAMES) <= query.keys():
        return None
    path = query.get("path", "")
    key = (query["tool"], query["version"], query["type"])
    file = locate_file(root, key, path)
    if file is None:
        return None
    headers = {"Content-Security-Policy": FILE_POLICY}
    if query.get("download") == "1":
        headers["Content-Disposition"] = attachment(path)
    return media_type(path), file, headers


def load(
    file: Path, limit: int | None, *, content: bool = True
) -> tuple[int, bytes] | None:
    """Get the size of a file and, only if asked for and allowed, its content.

    Args:
        file: The file.
        limit: The largest size to read, in bytes, if there is one.
        content: Whether to read the content.

    Returns:
        The size and the content (empty without ``content``), or ``None`` if
        the file is larger than the limit.

    Raises:
        OSError: If the file can't be read.
    """
    with file.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if limit is not None and size > limit:
            return None
        if not content:
            return size, b""
        # No more than checked, also if the file grows in the meantime
        data = stream.read(size)
        return len(data), data


def pixels(data: bytes) -> int | None:
    """Count the pixels of an image, by its header.

    A decoder allocates memory for all of them, however small the file is.

    Args:
        data: The content of the file.

    Returns:
        Width times height; ``None`` if the content isn't PNG or JPEG
        (browsers show an image by its content, whatever its media type), its
        size isn't where decoders look for it, or it is a JPEG file with more
        than :data:`_JPEG_MAX_SCANS` scans.
    """
    size: tuple[int, int] | None = None
    if data.startswith(_PNG_START):
        size = _unpack(">II", data, len(_PNG_START))
    elif data.startswith(b"\xff\xd8") and data.count(b"\xff\xda") <= _JPEG_MAX_SCANS:
        size = _jpeg_size(data)
    # A height of 0 in a JPEG file means that it follows after the first scan
    return size[0] * size[1] or None if size else None


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """Get the size in the frame header of a JPEG file.

    Args:
        data: The content of the file.

    Returns:
        The height and the width, or ``None`` if the segments before the frame
        header, or the header itself, aren't well-formed.
    """
    at = 2
    for _ in range(_JPEG_MAX_STEPS):
        segment = _unpack(">BB", data, at)
        if segment is None or segment[0] != 0xFF:
            return None
        marker = segment[1]
        if marker == 0xFF:  # Fill byte
            at += 1
            continue
        if marker in _JPEG_FRAMES:
            # After the marker, the length and the precision
            return _unpack(">HH", data, at + 5)
        length = _unpack(">BH", data, at + 1)
        # Without a length: no header, or the image data begins
        if marker not in _JPEG_SEGMENTS or length is None or length[1] < 2:
            return None
        at += 2 + length[1]
    return None


def _unpack(layout: str, data: bytes, at: int) -> tuple[int, int] | None:
    """Read two numbers.

    Args:
        layout: The format of the numbers, for :mod:`struct`.
        data: The bytes.
        at: Where the numbers start.

    Returns:
        The numbers, or ``None`` if the data ends before.
    """
    try:
        first, second = struct.unpack_from(layout, data, at)
    except struct.error:
        return None
    return first, second


def workflow_key(schema: Any) -> Key | None:
    """Get the ids of a workflow from its IO schema.

    Args:
        schema: The IO schema.

    Returns:
        The tool id, version id and descriptor type of ``x-ga4gh-workflow``,
        or ``None`` if one is missing.
    """
    block = schema.get("x-ga4gh-workflow") if isinstance(schema, dict) else None
    if not isinstance(block, dict):
        return None
    ids = [
        block.get(key) for key in ("trs_tool_id", "trs_version_id", "descriptor_type")
    ]
    if not all(isinstance(value, str) for value in ids):
        return None
    return str(ids[0]), str(ids[1]), str(ids[2])


def load_object(root: Path, key: Key) -> tuple[Path, Any] | None:
    """Read the normalised outputs object of a workflow.

    Args:
        root: The directory whose subdirectories are workflows.
        key: The ids of the workflow.

    Returns:
        The directory of the workflow, the first one with these ids by name,
        and the object; ``None`` if there is no such workflow, or it has no
        mock outputs.

    Raises:
        OSError: If ``root`` can't be listed, or the object can't be read.
        ValueError: If the object isn't JSON in UTF-8.
    """
    for directory in sorted(root.iterdir()):
        try:
            schema = _read_json(root, directory / SCHEMA_NAME)
        except FAILURES:
            continue  # Not a workflow, or a broken one, which the TRS stub reports
        if workflow_key(schema) == key:
            try:
                return directory, _read_json(root, directory / OBJECT_NAME)
            except FileNotFoundError:
                return None
    return None


def listed_path(uri: str) -> str:
    """Get the path of a listed file, checked as the output normaliser does.

    Args:
        uri: A URI that starts with :data:`BASE_URI`.

    Returns:
        The decoded path relative to ``mock-outputs/``.

    Raises:
        ValueError: If the URI has a query, a fragment or a wrong escape, or a
            segment that is empty, ``.`` or ``..``, or has a slash, a backslash
            or a control character, or the first segment has a colon.
    """
    rest = uri.removeprefix(BASE_URI)
    segments = [unquote(segment, errors="strict") for segment in rest.split("/")]
    if (
        "?" in rest
        or "#" in rest
        or _BAD_ESCAPE.search(rest)
        or ":" in segments[0]
        or any(s in ("", ".", "..") or _FORBIDDEN.search(s) for s in segments)
    ):
        raise ValueError(f"not the URI of a file of the run: {uri}")
    return "/".join(segments)


def with_urls(value: Any, url: Callable[[str], str]) -> Any:
    """Replace the URIs of the made-up run in a value.

    Args:
        value: The normalised outputs object, or a value in it.
        url: Gives the URL of a file for its path.

    Returns:
        The value, with URLs for the URIs that start with :data:`BASE_URI`.

    Raises:
        ValueError: If such a URI isn't that of a file (see
            :func:`listed_path`).
    """
    if isinstance(value, dict):
        return {name: with_urls(item, url) for name, item in value.items()}
    if isinstance(value, list):
        return [with_urls(item, url) for item in value]
    if isinstance(value, str) and value.startswith(BASE_URI):
        return url(listed_path(value))
    return value


def locate_file(root: Path, key: Key, path: str) -> Path | None:
    """Find a mock output file of a workflow.

    Args:
        root: The directory whose subdirectories are workflows.
        key: The ids of the workflow.
        path: The path of the file, relative to ``mock-outputs/``.

    Returns:
        The file; ``None`` if the object of the workflow doesn't list it, or
        there is no such file.

    Raises:
        OSError: If the object can't be read.
        ValueError: If the object isn't valid.
    """
    found = load_object(root, key)
    if found is None:
        return None
    directory, outputs = found
    listed: list[str] = []

    def collect(name: str) -> str:
        listed.append(name)
        return name

    with_urls(outputs, collect)
    if path not in listed:
        return None
    try:
        return _regular_file(root, directory / FILES_NAME / path)
    except FileNotFoundError:
        return None


def media_type(path: str) -> str:
    """Get the media type of a file.

    Args:
        path: The path of the file.

    Returns:
        The value of ``Content-Type``.
    """
    return MEDIA_TYPES.get(Path(path).suffix.lower(), OTHER_MEDIA_TYPE)


def attachment(path: str) -> str:
    """Build the ``Content-Disposition`` of a download (RFC 6266).

    Args:
        path: The path of the file.

    Returns:
        The value of the header, with the name of the file percent-encoded and
        U+FFFD for characters that change the direction of text, as the page
        shows it.
    """
    name = quote(_DIRECTION.sub("\ufffd", path.rsplit("/", 1)[-1]), safe="")
    return f"attachment; filename*=UTF-8''{name}"


def _read_json(root: Path, path: Path) -> Any:
    """Read a JSON file below a directory (see :func:`_read`).

    Args:
        root: The directory.
        path: The file.

    Returns:
        The parsed content.

    Raises:
        OSError: If the file can't be read.
        ValueError: If the file isn't JSON in UTF-8.
    """
    return json.loads(_read(root, path).decode("utf-8"))


def _read(root: Path, path: Path) -> bytes:
    """Read a regular file below a directory (see :func:`_regular_file`).

    Args:
        root: The directory.
        path: The file.

    Returns:
        The content.

    Raises:
        OSError: If the file can't be read.
    """
    return _regular_file(root, path).read_bytes()


def _regular_file(root: Path, path: Path) -> Path:
    """Find a regular file below a directory, without following links.

    Args:
        root: The directory, which may be behind a link itself.
        path: The file, a path that starts with ``root``.

    Returns:
        The file, with the links to ``root`` resolved.

    Raises:
        FileNotFoundError: If there is no such regular file, or a link leads
            to it: files outside the directory are never read.
        OSError: If the file can't be looked up.
    """
    real = root.resolve() / path.relative_to(root)
    # Not Path.resolve(), which fails for a link to itself before Python 3.13
    if os.path.realpath(real) != str(real) or not real.is_file():
        raise FileNotFoundError(f"No such file: {path}")
    return real
