"""Check tool arguments against the JSON schema published in GET /tools.

The model reads these schemas to decide what to send, and the same schemas are
enforced here, so the documentation and the checks cannot drift apart. Only the parts
of JSON Schema the tools use are supported: string properties with ``enum`` and
``maxLength``, ``required``, and ``additionalProperties: false``. Date formats are
checked by the tool that parses them (timeutil), with a message saying what to send.

Unknown arguments are refused, not ignored. If the model invents a ``start_date``
filter and the tool silently ignored it, the model would present unfiltered results
as filtered: a wrong answer presented as right.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .errors import invalid

Schema = Mapping[str, Any]


def validate_args(schema: Schema, args: object) -> dict[str, str]:
    """Return the arguments with surrounding whitespace removed and blank optional
    arguments dropped (a blank optional argument means the same as leaving it out)."""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise invalid('\'args\' must be a JSON object, e.g. {"student_id": "ST012"}.')

    properties: Mapping[str, Schema] = schema["properties"]
    unknown = sorted(set(args) - set(properties))
    if unknown:
        accepted = ", ".join(properties) or "no arguments"
        raise invalid(f"Unknown argument(s): {', '.join(unknown)}. This tool accepts: {accepted}.")

    required = set(schema.get("required", ()))
    clean: dict[str, str] = {}
    for name, rules in properties.items():
        value = args.get(name)
        if isinstance(value, str):
            value = value.strip()
        if value is None or value == "":
            if name in required:
                raise invalid(f"'{name}' is required: {rules['description']}")
            continue
        clean[name] = _check(name, value, rules)
    return clean


def _check(name: str, value: object, rules: Schema) -> str:
    if rules["type"] != "string":  # every argument of every tool is a string
        raise NotImplementedError(f"schema type {rules['type']!r}")
    if not isinstance(value, str):
        raise invalid(f"'{name}' must be a string, got {type(value).__name__}.")
    allowed = rules.get("enum")
    if allowed is not None and value not in allowed:
        raise invalid(f"'{name}' must be one of {', '.join(allowed)} (or left out); got {value!r}.")
    limit = rules.get("maxLength")
    if limit is not None and len(value) > limit:
        raise invalid(f"'{name}' is too long: at most {limit} characters, got {len(value)}.")
    return value
