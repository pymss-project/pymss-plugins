"""Portable, advisory operation descriptions for pymss plugin API v2."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import stat
from typing import Any

MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_SOURCE_FILES = 5000
MAX_METADATA_BYTES = 2 * 1024 * 1024
FORM_OPERATION_LIMIT = 8
FIELD_TEXT_LIMIT = 500
UNIT_LIMIT = 16
_HINT_KEYS = {"order", "step", "unit"}
_FIELD_GROUPS = {"params", "inputs", "outputs"}
_FORM_INPUT_TYPES = {"audio", "file"}
_FORM_PARAM_TYPES = {"number", "integer", "string", "boolean"}
_IGNORED_DIRS = {".git", ".studio-deps", "__pycache__", "node_modules", ".venv", "venv", ".tmp", ".cache", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


def source_digest(directory: Path) -> str:
    """Match Studio's backend source fingerprint, including normalized text."""
    digest = hashlib.sha256()
    size = count = 0
    if directory.is_symlink():
        raise ValueError("Plugin metadata cannot follow a symbolic link")
    for parent, subdirs, files in os.walk(directory):
        parent = Path(parent)
        subdirs[:] = sorted(name for name in subdirs if name not in _IGNORED_DIRS and (parent != directory or name not in {"ui", "views"}))
        if any((parent / name).is_symlink() for name in subdirs):
            raise ValueError("Plugin metadata cannot follow a symbolic link")
        for name in sorted(files):
            path = parent / name
            if (parent == directory and name == "operations.json") or name in {".pymss-install.json", ".pymss-install-intent.tmp", ".pymss-python.json", ".studio-deps-pending", ".DS_Store", ".env"} or name.startswith(".env.") or path.suffix in {".pyc", ".pyo"}:
                continue
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Plugin metadata requires regular source files")
            count += 1
            if count > MAX_SOURCE_FILES or size + info.st_size > MAX_SOURCE_BYTES:
                raise ValueError("Plugin sources exceed metadata limits")
            with path.open("rb") as stream:
                content = stream.read(MAX_SOURCE_BYTES - size + 1)
            size += len(content)
            if size > MAX_SOURCE_BYTES:
                raise ValueError("Plugin sources exceed metadata limits")
            if b"\0" not in content:
                content = content.replace(b"\r\n", b"\n")
            digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(content)
            digest.update(b"\0")
    return digest.hexdigest()


def build_snapshot(directory: Path, project: dict[str, Any], descriptions: list[dict[str, Any]]) -> dict[str, Any]:
    plugin = project["tool"]["pymss"]["plugin"]
    if type(plugin.get("api_version")) is not int or plugin["api_version"] != 2:
        raise ValueError("Operation snapshots require plugin API v2")
    declared = [operation["id"] for operation in plugin.get("operations", [])]
    actual = [operation["id"] for operation in descriptions]
    if len(actual) != len(set(actual)) or len(declared) != len(set(declared)) or set(actual) != set(declared):
        raise ValueError(f"Operation descriptions do not match the manifest: {plugin['id']}")
    validate_presentation(project, descriptions)
    value = {
        "formatVersion": 1, "pluginApiVersion": 2, "pluginId": plugin["id"],
        "pluginVersion": project["project"]["version"], "sourceDigest": source_digest(directory),
        "operations": sorted(descriptions, key=lambda operation: operation["id"]),
    }
    if len(render_snapshot(value).encode("utf-8")) > MAX_METADATA_BYTES:
        raise ValueError("Operation descriptions exceed metadata limits")
    return value


def validate_presentation(project: dict[str, Any], descriptions: list[dict[str, Any]]) -> None:
    """Check Studio form declarations against the registered descriptions.

    Studio ignores invalid presentation data at runtime; the build rejects it so
    that published packages never depend on that tolerance.
    """
    studio = project["tool"]["pymss"].get("studio", {})
    locales = studio.get("locales", {}) if isinstance(studio, dict) else None
    if not isinstance(locales, dict):
        raise ValueError("Studio metadata and its locales must be tables")
    operations = {operation["id"]: operation for operation in descriptions}
    for operation in descriptions:
        groups = {"params": operation.get("params", {}).get("properties", {}), "inputs": operation.get("inputs", {}), "outputs": operation.get("outputs", {})}
        for group, entries in groups.items():
            for name, schema in entries.items() if isinstance(entries, dict) else ():
                if isinstance(schema, dict) and "x-pymss" in schema:
                    _validate_hints(f"{operation['id']}: {group}.{name}", schema)

    forms = studio.get("form_operations")
    if forms is not None:
        if (not isinstance(forms, list) or not 1 <= len(forms) <= FORM_OPERATION_LIMIT
                or not all(isinstance(value, str) for value in forms) or len(set(forms)) != len(forms)):
            raise ValueError(f"form_operations must list 1 to {FORM_OPERATION_LIMIT} unique operation ids")
        unknown = sorted(set(forms) - operations.keys())
        if unknown:
            raise ValueError("form_operations references undeclared operations: " + ", ".join(unknown))
        views = studio.get("views", [])
        if not isinstance(views, list):
            raise ValueError("Studio views must be an array of tables")
        if any(isinstance(view, dict) and view.get("id") == "form" for view in views):
            raise ValueError("Studio view id 'form' is reserved for form_operations")
        for operation_id in forms:
            _validate_form_operation(operations[operation_id])

    for language, locale in locales.items():
        fields = locale.get("fields") if isinstance(locale, dict) else None
        if fields is None:
            continue
        if not isinstance(fields, dict):
            raise ValueError(f"locales.{language}.fields must be a table")
        for operation_id, groups in fields.items():
            prefix = f"locales.{language}.fields.{operation_id}"
            operation = operations.get(operation_id)
            if operation is None:
                raise ValueError(f"{prefix}: operation is not declared by the plugin")
            if not isinstance(groups, dict) or set(groups) - _FIELD_GROUPS:
                raise ValueError(f"{prefix}: only params, inputs and outputs tables are allowed")
            for group, entries in groups.items():
                declared = operation.get("params", {}).get("properties", {}) if group == "params" else operation.get(group, {})
                if not isinstance(entries, dict):
                    raise ValueError(f"{prefix}.{group} must be a table")
                for name, entry in entries.items():
                    _validate_field_text(f"{prefix}.{group}.{name}", entry, declared.get(name), group=group)


def _validate_form_operation(operation: dict[str, Any]) -> None:
    """Studio renders a form only from file inputs and scalar parameters."""
    prefix = f"form operation {operation['id']}"
    for name, port in operation.get("inputs", {}).items():
        if not isinstance(port, dict) or port.get("type") not in _FORM_INPUT_TYPES:
            raise ValueError(f"{prefix}: input {name} must be an audio or file port")
    for name, schema in operation.get("params", {}).get("properties", {}).items():
        kind = schema.get("type") if isinstance(schema, dict) else None
        if kind not in _FORM_PARAM_TYPES:
            raise ValueError(f"{prefix}: parameter {name} must be a number, integer, string or boolean")
        if "enum" in schema:
            choices = schema["enum"]
            if (kind == "boolean" or not isinstance(choices, list) or not choices
                    or not all(isinstance(choice, str) if kind == "string" else _finite(choice) for choice in choices)):
                raise ValueError(f"{prefix}: parameter {name} must list choices of its own type")


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _choice_key(value: Any) -> str:
    """Option labels are keyed as JavaScript formats the choice."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return value if isinstance(value, str) else repr(value)


def _validate_hints(prefix: str, schema: dict[str, Any]) -> None:
    hints = schema["x-pymss"]
    if not isinstance(hints, dict) or set(hints) - _HINT_KEYS:
        raise ValueError(f"{prefix}: x-pymss supports only {', '.join(sorted(_HINT_KEYS))}")
    numeric = schema.get("type") in {"number", "integer"}
    if "order" in hints and not _finite(hints["order"]):
        raise ValueError(f"{prefix}: x-pymss.order must be a finite number")
    if "step" in hints:
        step = hints["step"]
        if not numeric or not _finite(step) or step <= 0 or (schema["type"] == "integer" and step != int(step)):
            raise ValueError(f"{prefix}: x-pymss.step must be a positive step of a numeric parameter")
    if "unit" in hints:
        unit = hints["unit"]
        if not numeric or not isinstance(unit, str) or not unit.strip() or len(unit) > UNIT_LIMIT:
            raise ValueError(f"{prefix}: x-pymss.unit must be 1 to {UNIT_LIMIT} characters on a numeric parameter")


def _validate_field_text(prefix: str, entry: Any, declared: Any, *, group: str) -> None:
    if not isinstance(declared, dict):
        raise ValueError(f"{prefix}: field is not declared by the operation")
    # Studio shows descriptions for inputs and parameters, and choice labels for parameters.
    allowed = {"params": {"title", "description", "options"}, "inputs": {"title", "description"}, "outputs": {"title"}}[group]
    if not isinstance(entry, dict) or not entry or set(entry) - allowed:
        raise ValueError(f"{prefix}: supports only {', '.join(sorted(allowed))}")
    texts = [entry[key] for key in ("title", "description") if key in entry]
    options = entry.get("options")
    if options is not None:
        choices = declared.get("enum")
        if (not isinstance(options, dict) or not options or not isinstance(choices, list)
                or not set(options) <= {_choice_key(choice) for choice in choices if isinstance(choice, str) or _finite(choice)}):
            raise ValueError(f"{prefix}: options must label enum values of the parameter")
        texts.extend(options.values())
    if not all(isinstance(text, str) and text.strip() and len(text) <= FIELD_TEXT_LIMIT for text in texts):
        raise ValueError(f"{prefix}: text must be 1 to {FIELD_TEXT_LIMIT} characters")


def render_snapshot(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def validate_snapshot(directory: Path, project: dict[str, Any]) -> None:
    path = directory / "operations.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_METADATA_BYTES:
        raise ValueError(f"Operation snapshot is missing or invalid: {directory.name}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or type(value.get("formatVersion")) is not int or value["formatVersion"] != 1:
        raise ValueError(f"Invalid operation snapshot format: {directory.name}")
    descriptions = value.get("operations")
    if not isinstance(descriptions, list):
        raise ValueError(f"Invalid operation snapshot descriptions: {directory.name}")
    expected = build_snapshot(directory, project, descriptions)
    if value != expected:
        raise ValueError(f"Operation snapshot is stale: {directory.name}; regenerate operation metadata")
