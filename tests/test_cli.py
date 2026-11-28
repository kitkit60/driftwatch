"""Black-box CLI tests: real subprocess, real exit codes, no mocks."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "driftwatch.py")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = os.path.join(self.tmp.name, "baseline.json")

    def run_cli(self, args, stdin=None):
        return subprocess.run(
            [sys.executable, SCRIPT] + args,
            input=stdin, text=True, capture_output=True, timeout=30)

    def test_record_check_diff_exit_codes(self):
        payload = json.dumps({"id": 1, "name": "alpha", "items": []})
        r = self.run_cli(["record", "-o", self.base, "--json"], payload)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(self.base))

        r = self.run_cli(["check", self.base, "--json"], payload)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"], "safe")

        r = self.run_cli(["check", self.base, "--json"],
                         json.dumps({"id": 1, "name": "alpha", "items": [{"x": 1}]}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"], "safe")

        r = self.run_cli(["check", self.base, "--json"], json.dumps({"id": 1}))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"], "drift")

        broken = os.path.join(self.tmp.name, "other.json")
        self.run_cli(["record", "-o", broken, "--json"], json.dumps({"id": 1}))
        r = self.run_cli(["diff", self.base, broken, "--json"])
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_runtime_error_exit_code_two(self):
        r = self.run_cli(["check", os.path.join(self.tmp.name, "missing.json")])
        self.assertEqual(r.returncode, 2)
        self.assertIn("error:", r.stderr)

    def test_version_and_help(self):
        r = self.run_cli(["--version"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0.1.0", r.stdout)
        r = self.run_cli(["--help"])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_human_output_is_readable(self):
        payload = json.dumps({"id": 1, "name": "alpha"})
        self.run_cli(["record", "-o", self.base], payload)
        r = self.run_cli(["check", self.base], json.dumps({"id": 1}))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("DRIFT", r.stdout)
        self.assertIn("name", r.stdout)


if __name__ == "__main__":
    unittest.main()
