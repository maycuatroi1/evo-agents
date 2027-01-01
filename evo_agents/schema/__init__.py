"""A small JSON Schema validator: the subset the harness and protocol schemas use, on the standard library and PyYAML
(docs/kg-setup.md)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


@dataclass(frozen=True)
class Issue:
    path: str
    message: str
    severity: str = "error"

    def __str__(self) -> str:
        where = self.path or "<root>"
        return f"{self.severity}: {where}: {self.message}"


def _is_type(value, name: str) -> bool:
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = _TYPES.get(name)
    if expected is None:
        raise ValueError(f"unsupported schema type {name!r}")
    return isinstance(value, expected)


def _join(path: str, key) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else str(key)


def _check_type(value, schema: dict, path: str, issues: list[Issue]) -> bool:
    types = schema.get("type")
    if types is None:
        return True
    names = types if isinstance(types, list) else [types]
    if any(_is_type(value, name) for name in names):
        return True
    issues.append(Issue(path, f"expected {' or '.join(names)}, got {type(value).__name__}"))
    return False


def _check_string(value: str, schema: dict, path: str, issues: list[Issue]) -> None:
    if "pattern" in schema and not re.search(schema["pattern"], value):
        issues.append(Issue(path, f"does not match pattern {schema['pattern']!r}"))
    if "minLength" in schema and len(value) < schema["minLength"]:
        issues.append(Issue(path, f"shorter than {schema['minLength']} characters"))
    if "maxLength" in schema and len(value) > schema["maxLength"]:
        issues.append(Issue(path, f"longer than {schema['maxLength']} characters"))


def _check_number(value: float, schema: dict, path: str, issues: list[Issue]) -> None:
    if "minimum" in schema and value < schema["minimum"]:
        issues.append(Issue(path, f"must be >= {schema['minimum']}"))
    if "maximum" in schema and value > schema["maximum"]:
        issues.append(Issue(path, f"must be <= {schema['maximum']}"))


class Validator:
    def __init__(self, schema: dict):
        self.root = schema

    def _resolve(self, ref: str) -> dict:
        if not ref.startswith("#/"):
            raise ValueError(f"only local $ref is supported, got {ref!r}")
        node = self.root
        for part in ref[2:].split("/"):
            node = node[part]
        return node

    def validate(self, value) -> list[Issue]:
        issues: list[Issue] = []
        self._check(value, self.root, "", issues)
        return issues

    def _check(self, value, schema: dict, path: str, issues: list[Issue]) -> None:
        if schema.get("x-severity") == "warning":
            local: list[Issue] = []
            self._check_node(value, schema, path, local)
            issues.extend(Issue(i.path, i.message, "warning") for i in local)
            return
        self._check_node(value, schema, path, issues)

    def _check_node(self, value, schema: dict, path: str, issues: list[Issue]) -> None:
        if "$ref" in schema:
            self._check(value, self._resolve(schema["$ref"]), path, issues)
            return
        if not self._check_forms(value, schema, path, issues):
            return
        if not _check_type(value, schema, path, issues):
            return

        if "const" in schema and value != schema["const"]:
            issues.append(Issue(path, f"must equal {schema['const']!r}"))
        if "enum" in schema and value not in schema["enum"]:
            allowed = ", ".join(repr(v) for v in schema["enum"])
            issues.append(Issue(path, f"must be one of {allowed}, got {value!r}"))

        if isinstance(value, str):
            _check_string(value, schema, path, issues)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            _check_number(value, schema, path, issues)
        if isinstance(value, list):
            self._check_array(value, schema, path, issues)
        if isinstance(value, dict):
            self._check_object(value, schema, path, issues)

    def _check_forms(self, value, schema: dict, path: str, issues: list[Issue]) -> bool:
        if "anyOf" not in schema and "oneOf" not in schema:
            return True
        options = schema.get("anyOf") or schema.get("oneOf")
        matches = [opt for opt in options if not self._errors_only(value, opt, path)]
        if not matches:
            issues.append(Issue(path, "does not match any allowed form"))
            return False
        if "oneOf" in schema and len(matches) > 1:
            issues.append(Issue(path, "matches more than one form"))
            return False
        self._check(value, matches[0], path, issues)
        return True

    def _check_object(self, value: dict, schema: dict, path: str, issues: list[Issue]) -> None:
        for key in schema.get("required", []):
            if key not in value:
                issues.append(Issue(_join(path, key), "is required"))
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                self._check(item, props[key], _join(path, key), issues)
            elif isinstance(extra, dict):
                self._check(item, extra, _join(path, key), issues)
            elif extra is False:
                severity = "warning" if schema.get("x-unknown") == "warn" else "error"
                issues.append(Issue(_join(path, key), "unknown key", severity))

    def _check_array(self, value: list, schema: dict, path: str, issues: list[Issue]) -> None:
        if "minItems" in schema and len(value) < schema["minItems"]:
            issues.append(Issue(path, f"needs at least {schema['minItems']} item(s)"))
        if schema.get("uniqueItems"):
            seen: list = []
            for i, item in enumerate(value):
                if item in seen:
                    issues.append(Issue(_join(path, i), f"repeats {item!r}: each item may appear once"))
                else:
                    seen.append(item)
        if "items" in schema:
            for i, item in enumerate(value):
                self._check(item, schema["items"], _join(path, i), issues)

    def _errors_only(self, value, schema: dict, path: str) -> list[Issue]:
        found: list[Issue] = []
        self._check(value, schema, path, found)
        return [i for i in found if i.severity == "error"]


def validate(value, schema: dict) -> list[Issue]:
    return Validator(schema).validate(value)


def errors(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "error"]


SHOWN_KEYS = 20


def _key_list(keys: list[str]) -> str:
    more = f", and {len(keys) - SHOWN_KEYS} more" if len(keys) > SHOWN_KEYS else ""
    return ", ".join(keys[:SHOWN_KEYS]) + more


def bad_arguments(name: str, schema: dict, problems: list[Issue], shown: int) -> str:
    text = "; ".join(f"{i.path or 'arguments'}: {i.message}" for i in problems[:shown])
    accepted = [k for k in schema.get("properties") or {} if isinstance(k, str)]
    required = [k for k in schema.get("required") or [] if isinstance(k, str)]
    hints = []
    if accepted:
        hints.append(f"accepted keys: {_key_list(accepted)}")
    if required:
        hints.append(f"required keys: {_key_list(required)}")
    return f"bad arguments for {name}: {text}" + "".join(f". {h}" for h in hints)
