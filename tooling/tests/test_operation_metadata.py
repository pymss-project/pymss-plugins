from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest import mock

from tooling.scripts.generate_operation_metadata import ROOT, main, render_metadata
from tooling.scripts.operation_metadata import build_snapshot, render_snapshot, source_digest, validate_presentation, validate_snapshot


class OperationMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.package = Path(self.temporary.name)
        (self.package / "__init__.py").write_bytes(b"answer = 1\n")
        self.project = {"project": {"version": "1.0.0"}, "tool": {"pymss": {"plugin": {"id": "alice.tool", "api_version": 2, "operations": [{"id": "alice.tool.process"}]}}}}
        self.spec = {"id": "alice.tool.process", "schemaVersion": 1, "title": "Process", "description": "", "inputs": {}, "params": {"type": "object"}, "outputs": {}}

    def test_source_digest_has_a_stable_normalized_wire_definition(self):
        expected = hashlib.sha256(b"__init__.py\0answer = 1\n\0").hexdigest()
        self.assertEqual(source_digest(self.package), expected)
        (self.package / "__init__.py").write_bytes(b"answer = 1\r\n")
        self.assertEqual(source_digest(self.package), expected)
        for name in ("ui", "views", ".studio-deps", "__pycache__"):
            directory = self.package / name
            directory.mkdir()
            (directory / "generated.py").write_text("value = 3", encoding="utf-8")
        (self.package / "operations.json").write_text("{}", encoding="utf-8")
        (self.package / ".pymss-install.json").write_text("{}", encoding="utf-8")
        self.assertEqual(source_digest(self.package), expected)
        (self.package / "__init__.py").write_text("answer = 2\n", encoding="utf-8")
        self.assertNotEqual(source_digest(self.package), expected)

    def test_snapshot_requires_exact_declared_operation_set_and_json_values(self):
        snapshot = build_snapshot(self.package, self.project, [self.spec])
        self.assertEqual(snapshot["operations"], [self.spec])
        for descriptions in ([], [self.spec, self.spec], [{**self.spec, "id": "other.operation"}]):
            with self.subTest(descriptions=descriptions), self.assertRaisesRegex(ValueError, "manifest"):
                build_snapshot(self.package, self.project, descriptions)
        with self.assertRaises(ValueError):
            build_snapshot(self.package, self.project, [{**self.spec, "default": float("nan")}])

    def test_studio_form_declarations_are_checked_against_descriptions(self):
        spec = {**self.spec, "inputs": {"audio": {"type": "audio", "x-pymss": {"order": 1}}}, "outputs": {"audio": {"type": "audio"}}, "params": {
            "type": "object", "properties": {
                "gain": {"type": "number", "x-pymss": {"order": 1, "step": 0.5, "unit": "dB"}},
                "passes": {"type": "integer", "x-pymss": {"step": 1}},
                "mode": {"type": "string", "enum": ["fast", "fine"]},
                "rate": {"type": "number", "enum": [0.5, 1.0, 2]},
            },
        }}
        fields = {"alice.tool.process": {
            "params": {"gain": {"title": "增益"}, "mode": {"options": {"fast": "快速"}}, "rate": {"options": {"0.5": "半速", "1": "原速"}}},
            "inputs": {"audio": {"title": "输入音频", "description": "待处理的音频。"}},
            "outputs": {"audio": {"title": "输出音频"}},
        }}

        def project(studio):
            return {**self.project, "tool": {"pymss": {**self.project["tool"]["pymss"], "studio": studio}}}

        def with_hints(name, hints):
            properties = {**spec["params"]["properties"], name: {**spec["params"]["properties"][name], "x-pymss": hints}}
            return {**spec, "params": {**spec["params"], "properties": properties}}

        valid = {"form_operations": ["alice.tool.process"], "locales": {"zh-CN": {"title": "工具", "fields": fields}}}
        build_snapshot(self.package, project(valid), [spec])
        invalid_studio = {
            "undeclared": {"form_operations": ["alice.tool.other"]},
            "8 unique": {"form_operations": ["alice.tool.process", "alice.tool.process"]},
            "reserved": {"form_operations": ["alice.tool.process"], "views": [{"id": "form"}]},
            "not declared by the plugin": {"locales": {"en": {"fields": {"alice.tool.other": {}}}}},
            "only params": {"locales": {"en": {"fields": {"alice.tool.process": {"widgets": {}}}}}},
            "field is not declared": {"locales": {"en": {"fields": {"alice.tool.process": {"params": {"missing": {"title": "Missing"}}}}}}},
            "enum values": {"locales": {"en": {"fields": {"alice.tool.process": {"params": {"mode": {"options": {"slow": "Slow"}}}}}}}},
            "supports only description, title": {"locales": {"en": {"fields": {"alice.tool.process": {"inputs": {"audio": {"options": {}}}}}}}},
            "must be tables": {"locales": ["en"]},
            "supports only title": {"locales": {"en": {"fields": {"alice.tool.process": {"outputs": {"audio": {"description": "Unused"}}}}}}},
            "options must label": {"locales": {"en": {"fields": {"alice.tool.process": {"params": {"mode": {"options": {}}}}}}}},
            "views must be an array": {"form_operations": ["alice.tool.process"], "views": 5},
            "500 characters": {"locales": {"en": {"fields": {"alice.tool.process": {"params": {"gain": {"title": " "}}}}}}},
        }
        for message, studio in invalid_studio.items():
            with self.subTest(studio=message), self.assertRaisesRegex(ValueError, message):
                build_snapshot(self.package, project(studio), [spec])
        invalid_hints = {
            "supports only": with_hints("gain", {"widget": "slider"}),
            "order": with_hints("gain", {"order": "first"}),
            "step": with_hints("passes", {"step": 0.5}),
            "positive step": with_hints("gain", {"step": 0}),
            "numeric parameter": with_hints("mode", {"unit": "x"}),
            "16 characters": with_hints("gain", {"unit": "u" * 17}),
            "inputs.audio": {**spec, "inputs": {"audio": {"type": "audio", "x-pymss": {"step": 1}}}},
        }
        for message, description in invalid_hints.items():
            with self.subTest(hints=message), self.assertRaisesRegex(ValueError, message):
                build_snapshot(self.package, self.project, [description])
        # A listed operation must be one Studio can render as a form.
        unrenderable = {
            "input request must be an audio or file port": {**spec, "inputs": {"request": {"type": "object"}}},
            "choices of its own type": {**spec, "params": {"type": "object", "properties": {"mode": {"type": "string", "enum": [1, 2]}}}},
        }
        for message, description in unrenderable.items():
            with self.subTest(form=message), self.assertRaisesRegex(ValueError, message):
                build_snapshot(self.package, project({"form_operations": ["alice.tool.process"]}), [description])
        build_snapshot(self.package, project({}), [unrenderable["choices of its own type"]])

    def test_example_form_declarations_match_their_operations(self):
        checked = []
        for directory in sorted((ROOT / "examples").iterdir()):
            path = directory / "pyproject.toml"
            project = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            if "form_operations" not in project.get("tool", {}).get("pymss", {}).get("studio", {}):
                continue
            with self.subTest(example=directory.name):
                tables = project["tool"]["pymss"]
                declared = [*tables.get("commands", {}).get("operations", []), *tables.get("rpc_process", {}).get("operations", [])]
                descriptions = [{key: operation.get(key, {}) for key in ("inputs", "params", "outputs")} | {"id": operation["id"]} for operation in declared]
                validate_presentation(project, descriptions)
                checked.append(directory.name)
        self.assertIn("rust_text", checked)

    def test_line_endings_are_normalized_for_extensionless_and_other_text_files(self):
        paths = [self.package / name for name in ("README", "command.sh", "defaults.JSON")]
        for path in paths:
            path.write_bytes(b"first\nsecond\n")
        binary = self.package / "opaque.bin"
        binary.write_bytes(b"\0\r\n")
        expected = source_digest(self.package)
        for path in paths:
            path.write_bytes(b"first\r\nsecond\r\n")
        self.assertEqual(source_digest(self.package), expected)
        binary.write_bytes(b"\0\n")
        self.assertNotEqual(source_digest(self.package), expected)

    def test_source_edit_invalidates_existing_snapshot(self):
        path = self.package / "operations.json"
        path.write_text(render_snapshot(build_snapshot(self.package, self.project, [self.spec])), encoding="utf-8")
        validate_snapshot(self.package, self.project)
        (self.package / "__init__.py").write_text("answer = 3\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_snapshot(self.package, self.project)

    def test_check_reports_drift_without_overwriting_file(self):
        path = self.package / "operations.json"
        path.write_text("old", encoding="utf-8")
        with mock.patch("tooling.scripts.generate_operation_metadata.render_metadata", return_value={path: "new\n"}), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--check"]), 1)
            self.assertEqual(path.read_text(encoding="utf-8"), "old")
            self.assertEqual(main([]), 0)
            self.assertEqual(path.read_text(encoding="utf-8"), "new\n")
            self.assertEqual(main(["--check"]), 0)

    def test_committed_plugin_snapshots_match_their_sources(self):
        for path in sorted((ROOT / "plugins").glob("*/pyproject.toml")):
            with self.subTest(plugin=path.parent.name):
                project = tomllib.loads(path.read_text(encoding="utf-8"))
                validate_snapshot(path.parent, project)
                value = json.loads((path.parent / "operations.json").read_text(encoding="utf-8"))
                self.assertEqual(value["pluginId"], project["tool"]["pymss"]["plugin"]["id"])

    def test_selected_export_does_not_import_an_unrelated_broken_plugin(self):
        selected = self.package / "selected"
        selected.mkdir()
        (selected / "pyproject.toml").write_text(
            '[project]\nname="selected"\nversion="1.0.0"\n'
            '[tool.pymss.plugin]\nid="metadata.selected"\napi_version=2\n'
            '[[tool.pymss.plugin.operations]]\nid="metadata.selected.run"\n', encoding="utf-8",
        )
        (selected / "__init__.py").write_text(
            'def setup(plugin):\n'
            '    plugin.register_operation(id="metadata.selected.run", params={"type":"object"}, '
            'inputs={}, outputs={}, run=lambda *args: {})\n', encoding="utf-8",
        )
        unrelated = self.package / "unrelated"
        unrelated.mkdir()
        (unrelated / "pyproject.toml").write_text(
            '[project]\nname="unrelated"\nversion="1.0.0"\n'
            '[tool.pymss.plugin]\nid="metadata.unrelated"\napi_version=2\n', encoding="utf-8",
        )
        marker = self.package / "unexpected-import"
        (unrelated / "__init__.py").write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).touch()\nraise RuntimeError("Unexpected import")\n', encoding="utf-8",
        )
        result = render_metadata(self.package, {"selected"})
        self.assertEqual(list(result), [selected / "operations.json"])
        self.assertFalse(marker.exists())
