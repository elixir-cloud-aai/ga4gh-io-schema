# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
# SPDX-License-Identifier: Apache-2.0

"""Check of what the references of an IO schema point to.

The meta-schema checks every place of an IO schema that holds a schema. A
reference may point anywhere in the document, also to places that hold
none (e.g., the ``default`` of an input), whose content the meta-schema
doesn't check as a schema; a meta-schema can't follow references.
"""

import contextlib
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NoReturn

from jsonschema.exceptions import ValidationError
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

if TYPE_CHECKING:  # pragma: no cover - for type checkers only
    # `referencing` defines the class in a private module only
    from referencing._core import Resolver

# The keywords that hold schemas, as in `$defs/node/$defs/subschemas` of the
# profile (a test compares them)
#: Keywords whose value is an object of schemas.
MAPS_OF_SCHEMAS = frozenset(
    {
        "$defs",
        "definitions",
        "dependencies",
        "dependentSchemas",
        "patternProperties",
        "properties",
    }
)
#: Keywords whose value is an array of schemas.
LISTS_OF_SCHEMAS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
#: Keywords whose value is a schema.
SINGLE_SCHEMAS = frozenset(
    {
        "additionalProperties",
        "contains",
        "contentSchema",
        "else",
        "if",
        "items",
        "not",
        "propertyNames",
        "then",
        "unevaluatedItems",
        "unevaluatedProperties",
        "x-ga4gh-tabular-schema",
    }
)

#: Base URI of an IO schema without an ``$id``, for its local references.
DOCUMENT_URI = "urn:ga4gh-io-schema:document"

# What `referencing` lets out besides `Unresolvable`: for pointers through a
# string or a number and names of array items, and if it can't read a nested
# schema of an older draft while it looks for an `$id` or an `$anchor`
_LOOKUP_ERRORS = (AttributeError, TypeError, ValueError)


def check_reference_targets(
    schema: dict[str, Any], check: Callable[[Any], None]
) -> None:
    """Check that the local references of an IO schema point to valid schemas.

    Follows ``$ref`` and ``$dynamicRef``, also those of the targets, and
    checks the targets outside the places that hold schemas. A target nested
    in another one is checked with it only, so that the work doesn't grow
    with the number of references.

    References to places that aren't in the document (a missing location or
    anchor, or another document) are left alone.

    Args:
        schema: The IO schema, valid against the profile.
        check: Checks that a value is a valid schema, including the schemas
            nested in it; raises a ``ValidationError`` if not.

    Raises:
        jsonschema.exceptions.ValidationError: If a reference points to
            content that isn't a valid schema, or can't be followed (e.g., a
            pointer into a string), with the location of the reference; or if
            a nested schema has the ``$id`` of the document.
    """
    uri = schema.get("$id", DOCUMENT_URI)
    # The document only, so that nothing else is looked up or retrieved
    registry: Registry = Registry().with_resource(
        uri, DRAFT202012.create_resource(schema)
    )
    # Once here instead of in every lookup that needs it; if it fails, so does
    # the first of these lookups
    with contextlib.suppress(*_LOOKUP_ERRORS):
        registry = registry.crawl()
    # A nested schema with the same `$id` would take over the references
    root = registry[uri].contents
    if root is not schema:
        raise ValidationError(
            f"The '$id' of the schema, '{root.get('$id')}', identifies the "
            "document itself.",
            path=_locate(schema, root),
            instance=root,
        )
    walk = _Walk()
    walk.add(schema, registry.resolver(uri))
    walk.nested.add(id(schema))
    # Everything that the profile has checked
    document = frozenset(walk.nested)
    # The first reference to each target that the profile hasn't checked
    targets: dict[int, tuple[dict[str, Any], str, dict[str, Any]]] = {}
    while walk.references:
        holder, keyword, resolver = walk.references.popleft()
        try:
            resolved = resolver.lookup(holder[keyword])
        except Unresolvable:
            continue
        except _LOOKUP_ERRORS as exc:
            _fail(schema, holder, keyword, "can't be resolved in the schema.", exc)
        target = resolved.contents
        if not isinstance(target, dict):
            # Only a boolean is valid
            _check(schema, holder, keyword, target, check)
            continue
        if id(target) not in walk.nested:
            targets.setdefault(id(target), (holder, keyword, target))
        walk.add(target, resolved.resolver)
        if id(target) not in document:
            # The lookup hasn't applied the `$id` of the target, if any, and
            # validators differ in whether it applies to its references
            walk.add(target, _enter(target, resolved.resolver))
    for holder, keyword, target in targets.values():
        # Not those found later to be nested in another target
        if id(target) not in walk.nested:
            _check(schema, holder, keyword, target, check)


class _Walk:
    """The schemas visited so far.

    Attributes:
        references: The references to follow: the schema that holds each,
            its keyword, and the resolver there.
        nested: Identities of the schemas nested in another schema, which are
            checked together with it.
    """

    def __init__(self) -> None:
        """Start without schemas."""
        self.references: deque[tuple[dict[str, Any], str, Resolver[Any]]] = deque()
        self.nested: set[int] = set()
        # By identity and base URI, on which the references depend
        self._visited: set[tuple[int, str]] = set()

    def add(self, schema: dict[str, Any], resolver: "Resolver[Any]") -> None:
        """Visit a schema and the schemas nested in it.

        The schema may be malformed: it is checked after its references are
        known.

        Args:
            schema: The schema.
            resolver: Resolver of the references of the schema.
        """
        stack = [(schema, resolver)]
        while stack:
            node, resolver = stack.pop()
            # `referencing` has no public name for the base URI
            key = (id(node), resolver._base_uri)
            if key in self._visited:
                continue
            self._visited.add(key)
            self.references.extend(
                (node, keyword, resolver)
                for keyword in ("$ref", "$dynamicRef")
                if isinstance(node.get(keyword), str)
            )
            nested = _nested_schemas(node)
            self.nested.update(map(id, nested))
            # Reversed, as the stack is read from its end: in document order
            stack.extend((child, _enter(child, resolver)) for child in reversed(nested))


def _nested_schemas(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """List the schemas directly in a schema, which may be malformed.

    Args:
        schema: The schema.

    Returns:
        The objects among its schemas; booleans have no references.
    """
    nested: list[Any] = []
    for keyword, value in schema.items():
        if keyword in MAPS_OF_SCHEMAS and isinstance(value, dict):
            nested.extend(value.values())
        elif keyword in LISTS_OF_SCHEMAS and isinstance(value, list):
            nested.extend(value)
        elif keyword in SINGLE_SCHEMAS:
            nested.append(value)
    # `dependencies` may also hold arrays
    return [child for child in nested if isinstance(child, dict)]


def _enter(schema: dict[str, Any], resolver: "Resolver[Any]") -> "Resolver[Any]":
    """Get the resolver in a schema, which may have an ``$id``.

    Args:
        schema: The schema, which may be malformed.
        resolver: The resolver around it.

    Returns:
        The resolver of the references of the schema.
    """
    if not isinstance(schema.get("$id"), str):
        return resolver
    # An `$id` that isn't a URI is an error of the schema, found by its check
    with contextlib.suppress(ValueError):
        return resolver.in_subresource(DRAFT202012.create_resource(schema))
    return resolver


def _check(
    schema: dict[str, Any],
    holder: dict[str, Any],
    keyword: str,
    target: Any,
    check: Callable[[Any], None],
) -> None:
    """Check the target of a reference.

    Args:
        schema: The IO schema.
        holder: The schema that holds the reference.
        keyword: Keyword of the reference.
        target: What it points to.
        check: Checks that a value is a valid schema.

    Raises:
        jsonschema.exceptions.ValidationError: If the target isn't valid,
            with the location of the reference.
    """
    try:
        check(target)
    except ValidationError as exc:
        reason = f"isn't a valid schema: {exc.message}"
        if exc.absolute_path:
            reason += f" (at {exc.json_path} of the target)"
        _fail(schema, holder, keyword, reason, exc)


def _fail(
    schema: dict[str, Any],
    holder: dict[str, Any],
    keyword: str,
    reason: str,
    cause: Exception,
) -> NoReturn:
    """Report a reference.

    Args:
        schema: The IO schema.
        holder: The schema that holds the reference.
        keyword: Keyword of the reference.
        reason: What is wrong with its target.
        cause: The error of the target.

    Raises:
        jsonschema.exceptions.ValidationError: Always.
    """
    raise ValidationError(
        f"'{keyword}' points to '{holder[keyword]}', which {reason}",
        path=(*_locate(schema, holder), keyword),
        instance=holder[keyword],
    ) from cause


def _locate(document: Any, node: dict[str, Any]) -> tuple[str | int, ...]:
    """Find an object in a document.

    Args:
        document: The document.
        node: The object, which must be in the document (by identity).

    Returns:
        The keys and indexes that lead to it.
    """
    queue: deque[tuple[Any, tuple[str | int, ...]]] = deque([(document, ())])
    while True:
        value, path = queue.popleft()
        if value is node:
            return path
        if isinstance(value, dict):
            queue.extend((item, (*path, key)) for key, item in value.items())
        elif isinstance(value, list):
            queue.extend((item, (*path, index)) for index, item in enumerate(value))
