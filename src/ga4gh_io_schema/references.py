# SPDX-FileCopyrightText: 2026 ELIXIR On-Cloud <cloud-service@elixir-europe.org>
# SPDX-License-Identifier: Apache-2.0

"""Check of what the references of an IO schema point to.

The meta-schema checks every place of an IO schema that holds a schema. A
reference may point anywhere in the document, also to places that hold
none (e.g., the ``default`` of an input), whose content the meta-schema
doesn't check as a schema; a meta-schema can't follow references.
"""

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

# Base URI of an IO schema without an `$id`, for its local references
_DOCUMENT_URI = "urn:ga4gh-io-schema:document"


def check_reference_targets(
    schema: dict[str, Any], check: Callable[[Any], None]
) -> None:
    """Check that the local references of an IO schema point to valid schemas.

    Follows ``$ref`` and ``$dynamicRef``, also those of the targets, and
    checks each target outside the places that hold schemas once.
    References that can't be resolved in the document are left alone.

    Args:
        schema: The IO schema, valid against the profile.
        check: Checks that a value is a valid schema, including the schemas
            nested in it; raises a ``ValidationError`` if not.

    Raises:
        jsonschema.exceptions.ValidationError: If a reference points to
            content that isn't a valid schema, with the location of the
            reference.
    """
    uri = schema.get("$id", _DOCUMENT_URI)
    # The document only, so that nothing else is looked up or retrieved
    registry: Registry = (
        Registry().with_resource(uri, DRAFT202012.create_resource(schema)).crawl()
    )
    # The schemas known to be valid, by identity: those that the profile has
    # checked, and the targets with the schemas nested in them
    valid: set[int] = set()
    # In full before the first target, so that no valid schema is checked again
    references = deque(_references(schema, registry.resolver(uri), valid))
    while references:
        holder, keyword, resolver = references.popleft()
        reference = holder[keyword]
        try:
            resolved = resolver.lookup(reference)
        except Unresolvable:
            continue
        # `referencing` lets these out for pointers through a string or a
        # number, and for names of array items
        except (AttributeError, TypeError, ValueError) as exc:
            _fail(schema, holder, keyword, "is no location in the schema.", exc)
        target = resolved.contents
        if isinstance(target, bool) or id(target) in valid:
            continue
        try:
            check(target)
        except ValidationError as exc:
            reason = f"isn't a valid schema: {exc.message}"
            if exc.absolute_path:
                reason += f" (at {exc.json_path} of the target)"
            _fail(schema, holder, keyword, reason, exc)
        references.extend(_references(target, resolved.resolver, valid))


#: A reference: the schema that holds it, its keyword, and the resolver there.
_Reference = tuple[dict[str, Any], str, "Resolver[Any]"]


def _references(
    schema: Any, resolver: "Resolver[Any]", visited: set[int]
) -> list[_Reference]:
    """List the references of a schema and of the schemas nested in it.

    Args:
        schema: The schema.
        resolver: Resolver of the references of the schema.
        visited: Identities of the schemas to leave out; those listed now
            are added.

    Returns:
        The references.
    """
    found: list[_Reference] = []
    stack = [(schema, resolver)]
    while stack:
        node, resolver = stack.pop()
        # Boolean schemas, and the arrays that `dependencies` may hold, have
        # no references
        if not isinstance(node, dict) or id(node) in visited:
            continue
        visited.add(id(node))
        found.extend(
            (node, keyword, resolver)
            for keyword in ("$ref", "$dynamicRef")
            if keyword in node
        )
        nested: list[Any] = []
        for keyword, value in node.items():
            if keyword in MAPS_OF_SCHEMAS:
                nested.extend(value.values())
            elif keyword in LISTS_OF_SCHEMAS:
                nested.extend(value)
            elif keyword in SINGLE_SCHEMAS:
                nested.append(value)
        # Reversed, as the stack is read from its end: in document order
        for child in reversed(nested):
            if isinstance(child, dict) and "$id" in child:
                resource = DRAFT202012.create_resource(child)
                stack.append((child, resolver.in_subresource(resource)))
            else:
                stack.append((child, resolver))
    return found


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
