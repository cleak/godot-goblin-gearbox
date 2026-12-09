"""Checks a JSON value against one of tools/verification/schemas/*.schema.json.

The standard library has no JSON Schema validator and the kit's tools need nothing else,
so this reads the part of JSON Schema those files use:

    type (a name or a list of names)   enum   const
    properties   required   additionalProperties (false, or a schema)
    items   minItems   uniqueItems
    pattern   minLength   minimum   maximum
    $ref to "#/$defs/<name>"   $defs   anyOf

and the words that say nothing about a value: $schema, $id, title, description. Any other
keyword is an error, in the schema and at once: a rule this cannot check must not read as
a rule that passed.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Any

SCHEMAS = Path(__file__).resolve().parent / "schemas"
ANNOTATIONS = frozenset({"$schema", "$id", "title", "description", "$defs"})
KEYWORDS = frozenset(
    {
        "type",
        "enum",
        "const",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "minItems",
        "uniqueItems",
        "pattern",
        "minLength",
        "minimum",
        "maximum",
        "$ref",
        "anyOf",
    }
)
TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
    "null": (type(None),),
}
REF_PREFIX = "#/$defs/"


class SchemaError(ValueError):
    """The schema itself cannot be used: an unknown keyword, type or reference."""


@cache
def load(name: str) -> dict:
    """The schema tools/verification/schemas/<name>.schema.json."""
    path = SCHEMAS / f"{name}.schema.json"
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SchemaError(f"cannot read the schema {path}: {error}") from error
    if not isinstance(schema, dict):
        raise SchemaError(f"the schema {path} must be a JSON object")
    return schema


def problems(value: Any, schema_name: str) -> list[str]:
    """Why `value` does not fit the schema `schema_name`: one line each, the place first
    ("requirements[2].id: ..."). Empty when it fits. Raises SchemaError for a schema
    this cannot read."""
    root = load(schema_name)
    found: list[str] = []
    _check(value, root, root, "", found)
    return found


def _is(value: Any, name: str) -> bool:
    if name not in TYPES:
        raise SchemaError(f"unknown type in a schema: {name!r}")
    # In JSON true is no number, whatever Python's bool is built on.
    if isinstance(value, bool) and name in ("integer", "number"):
        return False
    return isinstance(value, TYPES[name])


def _same(value: Any, other: Any) -> bool:
    """Whether two JSON values are equal. Python's `True == 1` is not asked: in JSON true
    is no number, here as in `_is`, at any depth of a list or an object."""
    if isinstance(value, bool) or isinstance(other, bool):
        return isinstance(value, bool) and isinstance(other, bool) and value == other
    if isinstance(value, list) and isinstance(other, list):
        return len(value) == len(other) and all(
            _same(left, right) for left, right in zip(value, other, strict=True)
        )
    if isinstance(value, dict) and isinstance(other, dict):
        return value.keys() == other.keys() and all(_same(value[key], other[key]) for key in value)
    return bool(value == other)


def _at(place: str, key: str | int) -> str:
    if isinstance(key, int):
        return f"{place}[{key}]"
    return f"{place}.{key}" if place else key


def _check(value: Any, schema: dict, root: dict, place: str, found: list[str]) -> None:
    unknown = sorted(set(schema) - KEYWORDS - ANNOTATIONS)
    if unknown:
        raise SchemaError(f"a schema keyword this validator does not check: {', '.join(unknown)}")
    where = place or "the document"
    if "$ref" in schema:
        name = str(schema["$ref"])
        target = root.get("$defs", {}).get(name.removeprefix(REF_PREFIX))
        if not name.startswith(REF_PREFIX) or not isinstance(target, dict):
            raise SchemaError(f"a $ref this validator cannot follow: {name}")
        _check(value, target, root, place, found)
    if "anyOf" in schema:
        attempts: list[list[str]] = []
        for option in schema["anyOf"]:
            attempt: list[str] = []
            _check(value, option, root, place, attempt)
            attempts.append(attempt)
        if all(attempts):
            # The option that came closest says most about what is wrong.
            found += min(attempts, key=len)
    if "type" in schema:
        wanted = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is(value, name) for name in wanted):
            found.append(f"{where}: must be {' or '.join(wanted)}, got {json.dumps(value)[:60]}")
            return
    if "const" in schema and not _same(value, schema["const"]):
        found.append(f"{where}: must be {json.dumps(schema['const'])}")
    if "enum" in schema and not any(_same(value, item) for item in schema["enum"]):
        allowed = ", ".join(json.dumps(item) for item in schema["enum"])
        found.append(f"{where}: must be one of {allowed}; got {json.dumps(value)[:60]}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            found.append(f"{where}: {value!r} does not match {schema['pattern']}")
        if len(value) < schema.get("minLength", 0):
            found.append(f"{where}: must have at least {schema['minLength']} character(s)")
    if isinstance(value, int | float) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            found.append(f"{where}: must be {schema['minimum']} or more, got {value}")
        if "maximum" in schema and value > schema["maximum"]:
            found.append(f"{where}: must be {schema['maximum']} or less, got {value}")
    if isinstance(value, list):
        _check_list(value, schema, root, place, found)
    if isinstance(value, dict):
        _check_object(value, schema, root, place, found)


def _check_list(value: list, schema: dict, root: dict, place: str, found: list[str]) -> None:
    where = place or "the document"
    if len(value) < schema.get("minItems", 0):
        found.append(f"{where}: must have at least {schema['minItems']} item(s)")
    if schema.get("uniqueItems"):
        seen = [json.dumps(item, sort_keys=True) for item in value]
        repeated = sorted({item for item in seen if seen.count(item) > 1})
        if repeated:
            found.append(f"{where}: an item is listed twice: {repeated[0][:60]}")
    if isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            _check(item, schema["items"], root, _at(place, index), found)


def _check_object(value: dict, schema: dict, root: dict, place: str, found: list[str]) -> None:
    where = place or "the document"
    for key in schema.get("required", []):
        if key not in value:
            found.append(f"{where}: missing '{key}'")
    known = schema.get("properties", {})
    for key, item in value.items():
        if key in known:
            _check(item, known[key], root, _at(place, key), found)
            continue
        extra = schema.get("additionalProperties", True)
        if extra is False:
            found.append(f"{where}: unknown key '{key}'")
        elif isinstance(extra, dict):
            _check(item, extra, root, _at(place, key), found)
