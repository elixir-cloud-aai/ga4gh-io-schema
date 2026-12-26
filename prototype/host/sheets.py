# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
#
# SPDX-License-Identifier: Apache-2.0

"""Writes the sample sheets of the form proof of concept.

Turns the rows that a user entered in the form's grid into a CSV or TSV
file, by the rules of "Writing tabular files" in
``docs/specification/keywords.md``. The rows are checked against
``x-ga4gh-tabular-schema`` before (see ``form_host.py``); this module
rejects only what no file of the dialect can hold. Cells are written as they
are, also those that a spreadsheet program would run as a formula: changing
them would change what the workflow reads.
"""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

#: The media types that the rules cover, with the extension of the file and
#: the media type to declare for it.
MEDIA_TYPES = {
    "text/csv": ("csv", "text/csv; charset=utf-8; header=present"),
    "text/tab-separated-values": (
        "tsv",
        "text/tab-separated-values; charset=utf-8",
    ),
}
#: Control characters that no cell can have; CSV takes line breaks (quoted).
CONTROL = re.compile(r"[\x00-\x09\x0b\x0c\x0e-\x1f\x7f]")
#: What splits a field or a record of a TSV file, which has no quoting.
TSV_BREAK = re.compile(r"[\t\r\n]")
#: What makes a field of a CSV file need quotes.
CSV_SPECIAL = re.compile(r'[,"\r\n]')

#: Location of a cell in the rows (index and column), or ``()`` for the file.
Location = tuple[str | int, ...]


@dataclass(frozen=True)
class Attachment:
    """A file to attach to a run request.

    Attributes:
        name: The file name, which is also its relative path in the values.
        media_type: The media type, with its parameters.
        content: The text of the file, to be encoded as UTF-8.
    """

    name: str
    media_type: str
    content: str

    def to_json(self) -> dict[str, str]:
        """Describe the attachment for the page.

        Returns:
            The attributes, as a JSON object.
        """
        return asdict(self)


class SheetError(ValueError):
    """Rows that can't be written.

    Attributes:
        errors: The location and the message of each failure.
    """

    def __init__(self, errors: Sequence[tuple[Location, str]]) -> None:
        """Initialise the error.

        Args:
            errors: The location and the message of each failure.
        """
        super().__init__("; ".join(message for _, message in errors))
        self.errors = list(errors)


def number_text(value: float) -> str:
    """Write a number as ECMAScript does (RFC 8785, Section 3.2.2.3).

    Args:
        value: A finite number.

    Returns:
        The shortest text that reads back as the same number, e.g., ``2``,
        ``0.000001`` or ``1e-7``.
    """
    if value == 0:
        return "0"
    # Python finds the same shortest digits, but formats them differently
    sign, digit_tuple, exponent = Decimal(repr(value)).as_tuple()
    assert isinstance(exponent, int)  # a finite number
    digits = "".join(map(str, digit_tuple))
    # The value is 0.<digits> * 10 ** point
    point = len(digits) + exponent
    digits = digits.rstrip("0")
    if len(digits) <= point <= 21:
        text = digits.ljust(point, "0")
    elif 0 < point <= 21:
        text = f"{digits[:point]}.{digits[point:]}"
    elif -6 < point <= 0:
        text = f"0.{'0' * -point}{digits}"
    else:
        fraction = f".{digits[1:]}" if len(digits) > 1 else ""
        text = f"{digits[0]}{fraction}e{point - 1:+d}"
    return f"-{text}" if sign else text


def cell_text(value: Any, column: Mapping[str, Any], media_type: str) -> str:
    """Write the value of a cell as text, not yet quoted.

    Args:
        value: The value, or ``None`` for an empty cell.
        column: The schema of the column, whose ``type`` tells integers
            from numbers.
        media_type: The media type of the file.

    Returns:
        The text.

    Raises:
        ValueError: If a cell of the file can't hold the value.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _number_cell(value, column)
    if not isinstance(value, str):
        raise ValueError("A cell holds one value, not a list or an object.")
    if media_type != "text/csv" and TSV_BREAK.search(value):
        raise ValueError("Cells of a TSV file can't contain tabs or line breaks.")
    if CONTROL.search(value):
        raise ValueError("Cells can't contain control characters.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("The text isn't valid Unicode.") from None
    return value


def _number_cell(value: int | float, column: Mapping[str, Any]) -> str:
    """Write a number by the type of its column.

    Args:
        value: The number.
        column: The schema of the column.

    Returns:
        The decimal digits for an ``integer`` column, else the number as
        :func:`number_text` writes it.

    Raises:
        ValueError: If the number isn't finite as an IEEE 754 double.
    """
    types = column.get("type")
    types = types if isinstance(types, list) else [types]
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise ValueError("The number isn't finite, or is too large.")
    if "integer" in types and "number" not in types:
        return str(int(value))
    return number_text(number)


def write_sheet(
    columns: Mapping[str, Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
    media_type: str,
) -> str:
    """Write rows as a CSV or TSV file with a header.

    Args:
        columns: The schema of each column, by its name, in the order of
            the columns.
        rows: The rows; members that aren't columns are not written.
        media_type: ``text/csv`` or ``text/tab-separated-values``.

    Returns:
        The text of the file.

    Raises:
        SheetError: If the file can't hold a column name or a cell.
    """
    errors: list[tuple[Location, str]] = []
    for name in columns:
        try:
            cell_text(name, {}, media_type)
        except ValueError as exc:
            errors.append(((), f"The column {name!r} can't be written: {exc}"))
    records = [list(columns)]
    for index, row in enumerate(rows):
        record = []
        for name, column in columns.items():
            try:
                record.append(cell_text(row.get(name), column, media_type))
            except ValueError as exc:
                errors.append(((index, name), str(exc)))
        if record == [""] and media_type != "text/csv":
            # An empty line, which TSV can't tell from no row
            errors.append(((index, next(iter(columns))), "The row can't be empty."))
        records.append(record)
    if errors:
        raise SheetError(errors)
    if media_type != "text/csv":
        return "".join("\t".join(record) + "\n" for record in records)
    return "".join(_csv_record(record) + "\r\n" for record in records)


def _csv_record(fields: Sequence[str]) -> str:
    """Write a record of a CSV file, without its line break.

    Args:
        fields: The fields.

    Returns:
        The fields, separated by commas and quoted where needed; ``""`` for
        a single empty field, so that the record isn't an empty line.
    """
    if list(fields) == [""]:
        return '""'
    return ",".join(
        '"' + field.replace('"', '""') + '"' if CSV_SPECIAL.search(field) else field
        for field in fields
    )
