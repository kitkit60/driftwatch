"""Unit tests for driftwatch schema inference, comparison and safety rules."""

import io
import json
import os
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import driftwatch as dw


class InferenceTests(unittest.TestCase):
    def test_scalar_types_and_bool_order(self):
        self.assertEqual(dw.infer(True)["type"], "boolean")
        self.assertEqual(dw.infer(7)["type"], "integer")
        self.assertEqual(dw.infer(1.5)["type"], "number")
        self.assertEqual(dw.infer("x")["type"], "string")

    def test_null_and_empty_array_are_unknown(self):
        null_node = dw.infer(None)
        self.assertEqual(null_node["kind"], "unknown")
        self.assertTrue(null_node["nullable"])
        array = dw.infer([])
        self.assertEqual(array["kind"], "array")
        self.assertEqual(array["items"]["kind"], "unknown")
        self.assertFalse(array["items"]["nullable"])

    def test_null_then_real_value_is_not_breaking(self):
        changes = []
        old = dw._object({"middle_name": dw._unknown(nullable=True)})
        new = dw._object({"middle_name": dw._scalar("string")})
        dw.compare(old, new, "", [], changes)
        self.assertFalse([c for c in changes if c["severity"] == "breaking"])
        self.assertTrue(any(c["kind"] == "unknown_resolved" for c in changes))

    def test_empty_array_then_populated_is_not_breaking(self):
        changes = []
        old = dw._object({"items": dw._array(dw._unknown())})
        new = dw._object({"items": dw._array(dw._scalar("string"))})
        dw.compare(old, new, "", [], changes)
        self.assertFalse([c for c in changes if c["severity"] == "breaking"])
        self.assertTrue(any(c["kind"] == "unknown_resolved" for c in changes))

    def test_ignore_paths_exact_wildcard_and_ancestor(self):
        patterns = ["meta.request_id", "items.*.timestamp", "secret"]
        data = {
            "meta": {"request_id": "abc", "count": 2},
            "items": [{"timestamp": "now", "id": 1}, {"timestamp": "later", "id": 2}],
            "secret": {"token": "hidden"},
            "keep": "yes",
        }
        result = dw.infer_data(data, patterns)
        fields = result["fields"]
        self.assertIn("count", fields["meta"]["fields"])
        self.assertNotIn("request_id", fields["meta"]["fields"])
        self.assertIn("id", fields["items"]["items"]["fields"])
        self.assertNotIn("timestamp", fields["items"]["items"]["fields"])
        self.assertNotIn("secret", fields)
        self.assertIn("keep", fields)

    def test_is_ignored_matches_ancestor(self):
        self.assertTrue(dw.is_ignored("secret.token.value", ["secret"]))
        self.assertTrue(dw.is_ignored("items.0.timestamp", ["items.*.timestamp"]))
        self.assertFalse(dw.is_ignored("items.0.id", ["items.*.timestamp"]))

    def test_merge_conflicting_scalars_becomes_union(self):
        merged = dw.merge(dw._scalar("integer"), dw._scalar("string"))
        self.assertEqual(merged["kind"], "union")
        self.assertEqual(merged["types"], ["integer", "string"])

    def test_integer_to_number_is_non_breaking(self):
        changes = []
        dw.compare(dw._scalar("integer"), dw._scalar("number"), "v", [], changes)
        self.assertEqual(changes[0]["severity"], "non_breaking")

    def test_string_to_integer_is_breaking(self):
        changes = []
        dw.compare(dw._scalar("string"), dw._scalar("integer"), "v", [], changes)
        self.assertEqual(changes[0]["severity"], "breaking")
        self.assertEqual(changes[0]["kind"], "type_changed")

    def test_nested_field_removal_is_breaking(self):
        changes = []
        old = dw._object({"data": dw._object({"id": dw._scalar("integer")})})
        new = dw._object({"data": dw._object({})})
        dw.compare(old, new, "", [], changes)
        self.assertEqual(changes[0]["path"], "data.id")
        self.assertEqual(changes[0]["severity"], "breaking")

    def test_array_item_field_removal_is_breaking(self):
        changes = []
        old = dw._array(dw._object({"id": dw._scalar("integer"),
                                    "name": dw._scalar("string")}))
        new = dw._array(dw._object({"id": dw._scalar("integer")}))
        dw.compare(old, new, "items", [], changes)
        self.assertTrue(any(c["path"] == "items.name" and
                            c["severity"] == "breaking" for c in changes))

    def test_added_field_is_non_breaking(self):
        changes = []
        old = dw._object({"a": dw._scalar("integer")})
        new = dw._object({"a": dw._scalar("integer"), "b": dw._scalar("string")})
        dw.compare(old, new, "", [], changes)
        self.assertEqual(changes[0]["kind"], "field_added")
        self.assertEqual(changes[0]["severity"], "non_breaking")

    def test_union_with_overlap_is_not_breaking(self):
        old = dw._union(["integer", "string"])
        new = dw._union(["integer", "boolean"])
        changes = []
        dw.compare(old, new, "v", [], changes)
        self.assertFalse([c for c in changes if c["severity"] == "breaking"])

    def test_removing_null_only_field_is_not_breaking(self):
        changes = []
        old = dw._object({"middle_name": dw._unknown(nullable=True)})
        new = dw._object({})
        dw.compare(old, new, "", [], changes)
        self.assertEqual(changes[0]["kind"], "optional_field_removed")
        self.assertEqual(changes[0]["severity"], "non_breaking")

    def test_fully_ignored_object_is_dropped(self):
        result = dw.infer_data({"meta": {"request_id": "x"}}, ["meta.request_id"])
        self.assertNotIn("meta", result["fields"])


class SafetyTests(unittest.TestCase):
    def test_header_parsing_rejects_bad_name_without_leaking_value(self):
        with self.assertRaises(dw.DriftwatchError) as ctx:
            dw.parse_headers(["Bad Header SUPERSECRETVALUE: x"])
        self.assertNotIn("SUPERSECRETVALUE", str(ctx.exception))

    def test_header_parsing_rejects_missing_colon_without_leaking_value(self):
        with self.assertRaises(dw.DriftwatchError) as ctx:
            dw.parse_headers(["Authorization SUPERSECRETVALUE"])
        self.assertNotIn("SUPERSECRETVALUE", str(ctx.exception))

    def test_sanitize_url_removes_credentials_and_query_values(self):
        url = "https://user:PASSWORD@api.example.com/v1/items?token=SECRET&page=2#frag"
        clean = dw.sanitize_url(url)
        self.assertNotIn("PASSWORD", clean)
        self.assertNotIn("SECRET", clean)
        self.assertNotIn("frag", clean)
        self.assertIn("api.example.com/v1/items", clean)
        self.assertIn("token=REDACTED", clean)

    def test_snapshot_never_stores_values_or_header_secrets(self):
        data = {"token": "SUPERSECRETVALUE", "count": 3}
        meta = {"type": "url", "value": dw.sanitize_url(
            "https://api.example.com/x?key=SUPERSECRETVALUE")}
        snapshot = dw.make_snapshot(data, meta, [], ["Authorization"])
        text = json.dumps(snapshot)
        self.assertNotIn("SUPERSECRETVALUE", text)
        self.assertEqual(snapshot["source"]["header_names"], ["authorization"])

    def test_http_error_message_does_not_leak_header_value(self):
        out = io.StringIO()
        err = io.StringIO()
        with patch.object(dw.urllib.request, "urlopen", side_effect=urllib.error.HTTPError(
                "https://api.example.com/x", 401, "Unauthorized", {}, None)):
            with redirect_stdout(out), redirect_stderr(err):
                code = dw.main(["record", "https://api.example.com/x", "-o", "unused.json",
                                "--header", "Authorization: Bearer SUPERSECRETVALUE"])
        self.assertEqual(code, 2)
        self.assertNotIn("SUPERSECRETVALUE", err.getvalue() + out.getvalue())
        self.assertIn("HTTP 401", err.getvalue())

    def test_url_error_is_sanitized(self):
        err = io.StringIO()
        with patch.object(dw.urllib.request, "urlopen",
                          side_effect=urllib.error.URLError("boom")):
            with redirect_stderr(err):
                code = dw.main(["record",
                                "https://api.example.com/x?token=SUPERSECRETVALUE",
                                "-o", "unused.json"])
        self.assertEqual(code, 2)
        self.assertNotIn("SUPERSECRETVALUE", err.getvalue())


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = os.path.join(self.tmp.name, "baseline.json")

    def run_cli(self, argv, payload=None):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(dw.sys, "stdin",
                          io.StringIO(json.dumps(payload) if payload is not None else "")):
            with redirect_stdout(out), redirect_stderr(err):
                code = dw.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_record_check_and_exit_codes(self):
        original = {"id": 1, "name": "alpha", "meta": {"request_id": "volatile"}}
        code, out, err = self.run_cli(
            ["record", "-o", self.base, "--json", "--ignore-path", "meta.request_id"],
            original)
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(os.path.exists(self.base))

        code, out, err = self.run_cli(["check", "-", self.base, "--json"], original)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["status"], "safe")

        changed = {"id": 1}
        code, out, err = self.run_cli(["check", "-", self.base, "--json"], changed)
        self.assertEqual(code, 1, err)
        report = json.loads(out)
        self.assertEqual(report["status"], "drift")
        self.assertTrue(any(c["kind"] == "field_removed" for c in report["changes"]))

    def test_stdin_single_argument_check(self):
        payload = {"id": 1}
        self.run_cli(["record", "-o", self.base], payload)
        code, out, err = self.run_cli(["check", self.base], payload)
        self.assertEqual(code, 0, err)
        self.assertIn("SAFE", out)

    def test_check_with_cli_ignore_suppresses_drift(self):
        self.run_cli(["record", "-o", self.base], {"id": 1, "token": "a"})
        code, out, err = self.run_cli(
            ["check", "-", self.base, "--ignore-path", "token", "--json"], {"id": 1})
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["breaking_count"], 0)

    def test_diff_two_snapshots(self):
        old_path = os.path.join(self.tmp.name, "old.json")
        new_path = os.path.join(self.tmp.name, "new.json")
        self.run_cli(["record", "-o", old_path], {"id": 1, "name": "a"})
        self.run_cli(["record", "-o", new_path], {"id": 1})
        code, out, err = self.run_cli(["diff", old_path, new_path, "--json"])
        self.assertEqual(code, 1, err)
        self.assertEqual(json.loads(out)["command"], "diff")

    def test_missing_baseline_is_runtime_error(self):
        code, out, err = self.run_cli(["check", os.path.join(self.tmp.name, "nope.json")])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_invalid_json_input_is_runtime_error(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(dw.sys, "stdin", io.StringIO("{not json")):
            with redirect_stdout(out), redirect_stderr(err):
                code = dw.main(["record", "-o", self.base])
        self.assertEqual(code, 2)
        self.assertIn("invalid JSON", err.getvalue())

    def test_malformed_snapshot_is_runtime_error(self):
        with open(self.base, "w", encoding="utf-8") as handle:
            handle.write('{"tool": "driftwatch", "schema_version": 1}')
        code, out, err = self.run_cli(["check", self.base], {"a": 1})
        self.assertEqual(code, 2)
        self.assertIn("not a driftwatch snapshot", err)

    def test_empty_stdin_is_runtime_error(self):
        code, out, err = self.run_cli(["record", "-o", self.base], None)
        self.assertEqual(code, 2)
        self.assertIn("no JSON", err)


if __name__ == "__main__":
    unittest.main()
