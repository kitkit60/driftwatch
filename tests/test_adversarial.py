"""Adversarial and property-based regression tests for driftwatch.

These tests cover hostile inputs that the original suite did not exercise:
nesting bombs, corrupted baselines, invalid CLI values, Unicode, duplicate
requests, concurrent execution and property-based round trips.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import driftwatch as dw

VENV_PYTHON = sys.executable
SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "driftwatch.py")


def cli(args, stdin=None):
    return subprocess.run(
        [VENV_PYTHON, SCRIPT, *args], input=stdin, text=True,
        capture_output=True, timeout=30, check=False)


class HostileInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = os.path.join(self.tmp.name, "base.json")
        r = cli(["record", "-o", self.base], json.dumps({"id": 1}))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_deeply_nested_record_is_runtime_error_not_drift(self):
        payload = "[" * 2000 + "1" + "]" * 2000
        r = cli(["record", "-o", os.path.join(self.tmp.name, "deep.json")], payload)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("error:", r.stderr)

    def test_deeply_nested_current_payload_is_runtime_error(self):
        payload = "[" * 2000 + "1" + "]" * 2000
        r = cli(["check", self.base], payload)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)

    def test_corrupt_baseline_nodes_are_runtime_errors(self):
        bad_nodes = [
            ["not", "a", "node"],
            {"kind": "scalar"},
            {"kind": "object", "fields": "oops"},
            {"kind": "array"},
            {"kind": "weird"},
            {"kind": "scalar", "type": "string", "nullable": "yes"},
            {"kind": "union", "types": "string"},
            {"kind": "array", "items": {"kind": None}},
        ]
        for i, node in enumerate(bad_nodes):
            path = os.path.join(self.tmp.name, "bad%d.json" % i)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"tool": "driftwatch", "schema_version": 1,
                           "schema": node}, handle)
            r = cli(["check", path], json.dumps({"id": 1}))
            with self.subTest(node=node):
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_oversized_baseline_tree_is_rejected(self):
        node = dw._scalar("string")
        for _ in range(250):
            node = dw._array(node)
        path = os.path.join(self.tmp.name, "deepbase.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"tool": "driftwatch", "schema_version": 1,
                       "schema": node}, handle)
        r = cli(["check", path], json.dumps({"id": 1}))
        self.assertEqual(r.returncode, 2)
        self.assertIn("nested", r.stderr)

    def test_invalid_ignore_paths_type_is_rejected(self):
        path = os.path.join(self.tmp.name, "badignore.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"tool": "driftwatch", "schema_version": 1,
                       "ignore_paths": "abc", "schema": dw.infer_data({"id": 1}, [])},
                      handle)
        r = cli(["check", path], json.dumps({"id": 1}))
        self.assertEqual(r.returncode, 2)
        self.assertIn("ignore_paths", r.stderr)

    def test_invalid_timeouts_are_rejected(self):
        for value in ("-1", "0", "nan", "inf", "-inf"):
            with self.subTest(value=value):
                r = cli(["record", "-o", os.path.join(self.tmp.name, "t.json"),
                         "--timeout", value], json.dumps({"id": 1}))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("timeout", r.stderr)

    def test_heterogeneous_array_items_merge_without_crash(self):
        # Hypothesis found this: field membership was checked on the node
        # dict instead of its `fields` map, producing KeyError for a field
        # present in only one array element.
        payloads = [
            [{"": None}, {}],
            [{"id": 1}, {"name": "x"}, {}],
            [{"a": 1, "b": None}, {"b": 2}, {"c": [1]}],
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                r = cli(["record", "-o", self.base, "--json"], json.dumps(payload))
                self.assertEqual(r.returncode, 0, r.stderr)
                r = cli(["check", self.base, "--json"], json.dumps(payload))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(json.loads(r.stdout)["breaking_count"], 0)

    def test_unicode_and_large_payloads(self):
        payload = {"ключ": "значение 🌍", "items": [
            {"id": i, "name": " conductors and ünïcøde "} for i in range(2000)]}
        r = cli(["record", "-o", self.base, "--json"], json.dumps(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = cli(["check", self.base, "--json"], json.dumps(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"], "safe")

    def test_repeated_requests_are_idempotent(self):
        payload = json.dumps({"a": 1, "b": [{"x": True}, {"x": False}]})
        first = cli(["record", "-o", self.base, "--json"], payload)
        self.assertEqual(first.returncode, 0)
        with open(self.base, encoding="utf-8") as handle:
            old = json.load(handle)
        second = cli(["record", "-o", self.base, "--json"], payload)
        self.assertEqual(second.returncode, 0)
        with open(self.base, encoding="utf-8") as handle:
            new = json.load(handle)
        self.assertEqual(old["schema"], new["schema"])
        self.assertEqual(old["ignore_paths"], new["ignore_paths"])

    def test_concurrent_records_use_distinct_atomic_outputs(self):
        payload = json.dumps({"id": 1, "nested": {"v": "x"}})
        paths = [os.path.join(self.tmp.name, "c%d.json" % i) for i in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda p: cli(["record", "-o", p, "--json"], payload), paths))
        self.assertTrue(all(r.returncode == 0 for r in results),
                        [r.stderr for r in results])
        for path in paths:
            self.assertTrue(os.path.isfile(path))

    def test_partial_failure_does_not_replace_existing_baseline(self):
        with open(self.base, encoding="utf-8") as handle:
            original = handle.read()
        r = cli(["record", "-o", self.base], "{broken")
        self.assertEqual(r.returncode, 2)
        with open(self.base, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), original)


scalar = st.one_of(st.none(), st.booleans(), st.integers(),
                   st.floats(allow_nan=False, allow_infinity=False),
                   st.text(max_size=12))
json_values = st.recursive(
    scalar,
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(st.text(max_size=8), children, max_size=4)),
    max_leaves=12)


class PropertyTests(unittest.TestCase):
    @settings(max_examples=40, deadline=None,
              suppress_health_check=[HealthCheck.too_slow])
    @given(json_values)
    def test_record_then_check_is_safe_and_stores_no_values(self, value):
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "base.json")
            payload = json.dumps(value)
            r = cli(["record", "-o", base, "--json"], payload)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = cli(["check", base, "--json"], payload)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["breaking_count"], 0)
            with open(base, encoding="utf-8") as handle:
                text = handle.read()
            if isinstance(value, str) and value:
                self.assertNotIn(value, text)


if __name__ == "__main__":
    unittest.main()
