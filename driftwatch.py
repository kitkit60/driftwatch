#!/usr/bin/env python3
"""driftwatch - zero-config API and webhook schema drift detection.

Stdlib only. Raw values are never stored: snapshots contain inferred structure,
nullability and unknown markers so volatile fields do not create false alarms.

Exit codes: 0 safe, 1 breaking drift, 2 runtime error.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

__version__ = "0.1.1"

EXIT_SAFE = 0
EXIT_DRIFT = 1
EXIT_ERROR = 2

SNAPSHOT_VERSION = 1
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
DEFAULT_TIMEOUT = 10.0
MAX_SCHEMA_DEPTH = 200
VALID_KINDS = {"unknown", "scalar", "union", "array", "object"}

HEADER_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")


class DriftwatchError(Exception):
    """A runtime error that must map to exit code 2."""


# --------------------------------------------------------------------------
# Schema nodes
# --------------------------------------------------------------------------


def _unknown(nullable: bool = False) -> Dict[str, Any]:
    return {"kind": "unknown", "nullable": nullable}


def _scalar(kind: str, nullable: bool = False) -> Dict[str, Any]:
    return {"kind": "scalar", "type": kind, "nullable": nullable}


def _union(types: List[str], nullable: bool = False) -> Dict[str, Any]:
    return {"kind": "union", "types": sorted(set(types)), "nullable": nullable}


def _array(items: Dict[str, Any], nullable: bool = False) -> Dict[str, Any]:
    return {"kind": "array", "items": items, "nullable": nullable}


def _object(fields: Dict[str, Any], nullable: bool = False) -> Dict[str, Any]:
    return {"kind": "object", "fields": fields, "nullable": nullable}


def infer(value: Any) -> Dict[str, Any]:
    """Infer a structural node from one JSON value (no raw values retained)."""
    if value is None:
        return _unknown(nullable=True)
    if isinstance(value, bool):
        return _scalar("boolean")
    if isinstance(value, int):
        return _scalar("integer")
    if isinstance(value, float):
        return _scalar("number")
    if isinstance(value, str):
        return _scalar("string")
    if isinstance(value, list):
        items: Optional[Dict[str, Any]] = None
        for element in value:
            node = infer(element)
            items = node if items is None else merge(items, node)
        return _array(items if items is not None else _unknown())
    if isinstance(value, dict):
        return _object({str(key): infer(item) for key, item in value.items()})
    raise DriftwatchError("unsupported JSON value type: %s" % type(value).__name__)


def merge(left: Dict[str, Any], right: Dict[str, Any]) -> Dict[str, Any]:
    """Conservatively merge two observations from the same snapshot.

    Unknown absorbs information without turning it into a breaking change.
    Conflicting scalar types become a union; incompatible kinds become unknown.
    """
    nullable = bool(left.get("nullable")) or bool(right.get("nullable"))
    lk, rk = left.get("kind"), right.get("kind")

    if lk == "unknown" and rk == "unknown":
        return _unknown(nullable)
    if lk == "unknown":
        result = dict(right)
        result["nullable"] = nullable
        return result
    if rk == "unknown":
        result = dict(left)
        result["nullable"] = nullable
        return result

    if lk == "scalar" and rk == "scalar":
        lt, rt = left["type"], right["type"]
        if lt == rt:
            return _scalar(lt, nullable)
        if {lt, rt} == {"integer", "number"}:
            return _scalar("number", nullable)
        return _union([lt, rt], nullable)

    if lk == "union" and rk == "scalar":
        return _union(left["types"] + [right["type"]], nullable)
    if lk == "scalar" and rk == "union":
        return _union([left["type"]] + right["types"], nullable)
    if lk == "union" and rk == "union":
        return _union(left["types"] + right["types"], nullable)

    if lk == "array" and rk == "array":
        return _array(merge(left["items"], right["items"]), nullable)

    if lk == "object" and rk == "object":
        left_fields, right_fields = left["fields"], right["fields"]
        fields: Dict[str, Any] = {}
        for key in set(left_fields) | set(right_fields):
            if key in left_fields and key in right_fields:
                fields[key] = merge(left_fields[key], right_fields[key])
            elif key in left_fields:
                missing = dict(left_fields[key])
                missing["nullable"] = True
                fields[key] = missing
            else:
                missing = dict(right_fields[key])
                missing["nullable"] = True
                fields[key] = missing
        return _object(fields, nullable)

    # Mismatched kinds inside one sample are treated as unknown, not as drift.
    return _unknown(nullable)


# --------------------------------------------------------------------------
# Ignore paths
# --------------------------------------------------------------------------


def _child_path(path: str, key: str) -> str:
    return "%s.%s" % (path, key) if path else key


def is_ignored(path: str, patterns: List[str]) -> bool:
    """Match a dotted path or any ancestor against fnmatch-style glob rules.

    Array indices are normalized to '*' when paths are built, so a rule like
    `items.*.timestamp` matches `items.0.timestamp` and `items.7.timestamp`.
    A rule matching an ancestor ignores the whole subtree.
    """
    if not patterns:
        return False
    segments = path.split(".") if path else []
    candidates = [".".join(segments[:i]) for i in range(1, len(segments) + 1)]
    for pattern in patterns:
        for candidate in candidates:
            if fnmatch.fnmatchcase(candidate, pattern):
                return True
    return False


def infer_data(data: Any, patterns: List[str], path: str = "") -> Optional[Dict[str, Any]]:
    """Infer a schema, dropping ignored subtrees entirely."""
    if is_ignored(path, patterns):
        return None
    if isinstance(data, dict):
        fields: Dict[str, Any] = {}
        for key in sorted(data):
            child = infer_data(data[key], patterns, _child_path(path, str(key)))
            if child is not None:
                fields[str(key)] = child
        # A non-root object whose every child was ignored is not worth storing:
        # keeping an empty object would itself create a false drift signal.
        if path and data and not fields:
            return None
        return _object(fields)
    if isinstance(data, list):
        items: Optional[Dict[str, Any]] = None
        for element in data:
            node = infer_data(element, patterns, _child_path(path, "*"))
            if node is None:
                continue
            items = node if items is None else merge(items, node)
        return _array(items if items is not None else _unknown())
    return infer(data)


# --------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------


def _change(changes: List[Dict[str, str]], path: str, kind: str,
            severity: str, detail: str, old: str = "", new: str = "") -> None:
    changes.append({
        "path": path or "$",
        "kind": kind,
        "severity": severity,
        "detail": detail,
        "old": old,
        "new": new,
    })


def describe_node(node: Dict[str, Any]) -> str:
    kind = node.get("kind", "unknown")
    if kind == "scalar":
        text = node.get("type", "?")
    elif kind == "union":
        text = "union(%s)" % "|".join(node.get("types", []))
    elif kind == "array":
        text = "array<%s>" % describe_node(node.get("items", _unknown()))
    elif kind == "object":
        text = "object{%s}" % ", ".join(sorted(node.get("fields", {})))
    else:
        text = "unknown"
    if node.get("nullable"):
        text += "?"
    return text


def compare(old: Dict[str, Any], new: Dict[str, Any], path: str,
            patterns: List[str], changes: List[Dict[str, str]]) -> None:
    """Compare two nodes. Breaking changes are always reported."""
    if is_ignored(path, patterns):
        return

    old_kind, new_kind = old.get("kind"), new.get("kind")

    if old_kind == "unknown" and new_kind == "unknown":
        return
    if old_kind == "unknown":
        _change(changes, path, "unknown_resolved", "non_breaking",
                "unknown field resolved to %s" % describe_node(new),
                describe_node(old), describe_node(new))
        return
    if new_kind == "unknown":
        _change(changes, path, "unknown_introduced", "non_breaking",
                "value is null/empty; previously %s" % describe_node(old),
                describe_node(old), describe_node(new))
        return

    if old.get("nullable") != new.get("nullable"):
        _change(changes, path, "nullability_changed", "non_breaking",
                "nullability changed: %s -> %s" % (
                    "nullable" if old.get("nullable") else "non-null",
                    "nullable" if new.get("nullable") else "non-null"),
                describe_node(old), describe_node(new))

    if old_kind != new_kind:
        _change(changes, path, "kind_changed", "breaking",
                "kind changed: %s -> %s" % (old_kind, new_kind),
                describe_node(old), describe_node(new))
        return

    if old_kind == "scalar":
        ot, nt = old.get("type"), new.get("type")
        if ot == nt:
            return
        if ot == "integer" and nt == "number":
            _change(changes, path, "type_widened", "non_breaking",
                    "integer widened to number", describe_node(old), describe_node(new))
            return
        if ot == "number" and nt == "integer":
            _change(changes, path, "type_narrowed", "non_breaking",
                    "number narrowed to integer", describe_node(old), describe_node(new))
            return
        _change(changes, path, "type_changed", "breaking",
                "type changed: %s -> %s" % (ot, nt),
                describe_node(old), describe_node(new))
        return

    if old_kind == "union":
        old_types, new_types = set(old.get("types", [])), set(new.get("types", []))
        if old_types & new_types:
            _change(changes, path, "type_set_changed", "non_breaking",
                    "accepted types now %s" % "|".join(sorted(new_types)),
                    describe_node(old), describe_node(new))
        else:
            _change(changes, path, "type_set_changed", "breaking",
                    "no overlapping types: %s -> %s" % (
                        "|".join(sorted(old_types)), "|".join(sorted(new_types))),
                    describe_node(old), describe_node(new))
        return

    if old_kind == "array":
        compare(old.get("items", _unknown()), new.get("items", _unknown()),
                path, patterns, changes)
        return

    if old_kind == "object":
        old_fields, new_fields = old.get("fields", {}), new.get("fields", {})
        for key in sorted(old_fields):
            child_path = _child_path(path, key)
            if key not in new_fields:
                if not is_ignored(child_path, patterns):
                    was_null_only = old_fields[key].get("kind") == "unknown"
                    _change(changes, child_path,
                            "optional_field_removed" if was_null_only else "field_removed",
                            "non_breaking" if was_null_only else "breaking",
                            "null-only field removed" if was_null_only else "field removed",
                            describe_node(old_fields[key]), "absent")
                continue
            compare(old_fields[key], new_fields[key], child_path, patterns, changes)
        for key in sorted(new_fields):
            child_path = _child_path(path, key)
            if key not in old_fields and not is_ignored(child_path, patterns):
                _change(changes, child_path, "field_added", "non_breaking",
                        "field added", "absent", describe_node(new_fields[key]))


# --------------------------------------------------------------------------
# Sources, headers, snapshots
# --------------------------------------------------------------------------


def parse_headers(specs: List[str]) -> Dict[str, str]:
    """Parse `Name: value` pairs. Values are never echoed back."""
    headers: Dict[str, str] = {}
    for spec in specs:
        if ":" not in spec:
            raise DriftwatchError("invalid --header: expected 'Name: value'")
        name, value = spec.split(":", 1)
        name, value = name.strip(), value.strip()
        if not HEADER_NAME_RE.match(name):
            raise DriftwatchError("invalid --header name")
        if not value:
            raise DriftwatchError("invalid --header for %s: empty value" % name)
        headers[name] = value
    return headers


def sanitize_url(url: str) -> str:
    """Remove credentials, query values and fragments before storing a URL."""
    parts = urlsplit(url)
    netloc = parts.netloc
    if "@" in netloc:
        netloc = "REDACTED@" + netloc.rsplit("@", 1)[1]
    query = urlencode([(key, "REDACTED") for key, _ in parse_qsl(
        parts.query, keep_blank_values=True)])
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def load_json_text(text: str, label: str) -> Any:
    try:
        return json.loads(text.lstrip("\ufeff"))
    except (ValueError, TypeError) as exc:
        raise DriftwatchError("invalid JSON in %s: %s" % (label, exc))


def load_source(source: Optional[str], headers: Dict[str, str],
                timeout: float) -> Tuple[Any, Dict[str, str]]:
    """Load JSON from stdin, a local file, or an HTTP(S) endpoint."""
    if source is None or source == "-":
        text = sys.stdin.read()
        if not text.strip():
            raise DriftwatchError("no JSON received on stdin")
        return load_json_text(text, "stdin"), {"type": "stdin", "value": "stdin"}

    if source.startswith("http://") or source.startswith("https://"):
        request = urllib.request.Request(source, headers=dict(headers))
        request.add_header("User-Agent", "driftwatch/%s" % __version__)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise DriftwatchError("HTTP %s for %s" % (
                exc.code, sanitize_url(source)))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise DriftwatchError("request failed for %s: %s" % (
                sanitize_url(source), type(exc).__name__))
        if len(raw) > MAX_RESPONSE_BYTES:
            raise DriftwatchError("response exceeds %d bytes" % MAX_RESPONSE_BYTES)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise DriftwatchError("endpoint returned non-UTF-8 content")
        return load_json_text(text, sanitize_url(source)), {
            "type": "url", "value": sanitize_url(source)}

    try:
        with open(source, "r", encoding="utf-8-sig") as handle:
            text = handle.read()
    except OSError as exc:
        raise DriftwatchError("cannot read %s: %s" % (source, exc.strerror or "error"))
    return load_json_text(text, source), {
        "type": "file", "value": os.path.basename(source)}


def make_snapshot(data: Any, meta: Dict[str, str], patterns: List[str],
                  header_names: List[str]) -> Dict[str, Any]:
    return {
        "schema_version": SNAPSHOT_VERSION,
        "tool": "driftwatch",
        "version": __version__,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "source": {
            "type": meta.get("type", "unknown"),
            "value": meta.get("value", ""),
            "header_names": sorted(set(name.lower() for name in header_names)),
        },
        "ignore_paths": sorted(set(patterns)),
        "schema": infer_data(data, patterns),
    }


def validate_node(node: Any, where: str, depth: int = 0) -> None:
    """Reject corrupted baselines before comparison instead of crashing later."""
    if depth > MAX_SCHEMA_DEPTH:
        raise DriftwatchError("baseline schema too deeply nested at %s" % where)
    if not isinstance(node, dict):
        raise DriftwatchError("invalid schema node at %s" % where)
    kind = node.get("kind")
    if kind not in VALID_KINDS:
        raise DriftwatchError("invalid schema kind at %s" % where)
    if not isinstance(node.get("nullable", False), bool):
        raise DriftwatchError("invalid nullability at %s" % where)
    if kind == "scalar" and not isinstance(node.get("type"), str):
        raise DriftwatchError("invalid scalar type at %s" % where)
    if kind == "union":
        types = node.get("types")
        if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
            raise DriftwatchError("invalid union types at %s" % where)
    elif kind == "array":
        validate_node(node.get("items"), where, depth + 1)
    elif kind == "object":
        fields = node.get("fields")
        if not isinstance(fields, dict) or not all(isinstance(k, str) for k in fields):
            raise DriftwatchError("invalid object fields at %s" % where)
        for key, child in fields.items():
            validate_node(child, "%s.%s" % (where, key), depth + 1)


def load_snapshot(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise DriftwatchError("cannot read baseline %s: %s" % (
            path, exc.strerror or "error"))
    except ValueError as exc:
        raise DriftwatchError("invalid baseline JSON in %s: %s" % (path, exc))
    if not isinstance(data, dict) or data.get("schema") is None:
        raise DriftwatchError("not a driftwatch snapshot: %s" % path)
    if data.get("tool") != "driftwatch":
        raise DriftwatchError("unrecognized snapshot tool in %s" % path)
    if data.get("schema_version") != SNAPSHOT_VERSION:
        raise DriftwatchError("unsupported snapshot version in %s" % path)
    ignore_paths = data.get("ignore_paths", [])
    if not isinstance(ignore_paths, list) or not all(
            isinstance(p, str) for p in ignore_paths):
        raise DriftwatchError("invalid ignore_paths in %s" % path)
    validate_node(data["schema"], path)
    data["ignore_paths"] = ignore_paths
    return data


def write_snapshot(path: str, snapshot: Dict[str, Any]) -> None:
    directory = os.path.dirname(os.path.abspath(path)) or "."
    payload = json.dumps(snapshot, indent=2, sort_keys=True) + "\n"
    try:
        fd, temp_path = tempfile.mkstemp(prefix=".driftwatch-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(temp_path, path)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
    except OSError as exc:
        raise DriftwatchError("cannot write %s: %s" % (path, exc.strerror or "error"))


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------


def result_payload(command: str, status: str, changes: List[Dict[str, str]],
                   exit_code: int, **extra: Any) -> Dict[str, Any]:
    payload = {
        "command": command,
        "status": status,
        "exit_code": exit_code,
        "breaking_count": sum(1 for c in changes if c["severity"] == "breaking"),
        "non_breaking_count": sum(1 for c in changes if c["severity"] == "non_breaking"),
        "changes": changes,
    }
    payload.update(extra)
    return payload


def print_report(payload: Dict[str, Any]) -> None:
    if payload.get("json"):
        visible = {key: value for key, value in payload.items() if key != "json"}
        print(json.dumps(visible, indent=2, sort_keys=True))
        return
    command = payload["command"]
    if command == "record":
        print("driftwatch: recorded %s (%d bytes)" % (
            payload["written"], payload["bytes"]))
        if payload["ignore_paths"]:
            print("  ignored paths: %s" % ", ".join(payload["ignore_paths"]))
        return
    breaking = payload["breaking_count"]
    non_breaking = payload["non_breaking_count"]
    if breaking:
        print("driftwatch: DRIFT — %d breaking change(s), %d non-breaking" % (
            breaking, non_breaking))
    else:
        print("driftwatch: SAFE — no breaking drift (%d non-breaking)" % non_breaking)
    for change in payload["changes"]:
        marker = "!" if change["severity"] == "breaking" else "+"
        print("  %s %s: %s" % (marker, change["path"], change["detail"]))


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def cmd_record(args: argparse.Namespace) -> int:
    headers = parse_headers(args.header)
    data, meta = load_source(args.source, headers, args.timeout)
    snapshot = make_snapshot(data, meta, args.ignore_path, list(headers))
    write_snapshot(args.output, snapshot)
    payload = result_payload(
        "record", "ok", [], EXIT_SAFE,
        written=os.path.abspath(args.output),
        bytes=os.path.getsize(args.output),
        source=snapshot["source"],
        ignore_paths=snapshot["ignore_paths"],
        json=args.json)
    print_report(payload)
    return EXIT_SAFE


def _check(args: argparse.Namespace, command: str) -> int:
    ignore = list(args.ignore_path)
    if command == "check":
        if len(args.targets) == 1:
            source, baseline_path = "-", args.targets[0]
        elif len(args.targets) == 2:
            source, baseline_path = args.targets
        else:
            raise DriftwatchError("check expects [source] baseline.json")
        baseline = load_snapshot(baseline_path)
        ignore = sorted(set(ignore) | set(baseline.get("ignore_paths", [])))
        headers = parse_headers(args.header)
        data, _meta = load_source(source, headers, args.timeout)
        current_schema = infer_data(data, ignore)
        old_schema = baseline["schema"]
        label = "check"
    else:
        old_snapshot = load_snapshot(args.old)
        new_snapshot = load_snapshot(args.new)
        ignore = sorted(set(ignore)
                        | set(old_snapshot.get("ignore_paths", []))
                        | set(new_snapshot.get("ignore_paths", [])))
        old_schema = old_snapshot["schema"]
        current_schema = new_snapshot["schema"]
        label = "diff"

    changes: List[Dict[str, str]] = []
    compare(old_schema, current_schema, "", ignore, changes)
    breaking = any(c["severity"] == "breaking" for c in changes)
    exit_code = EXIT_DRIFT if breaking else EXIT_SAFE
    payload = result_payload(
        label, "drift" if breaking else "safe", changes, exit_code,
        ignore_paths=ignore, json=args.json)
    print_report(payload)
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="driftwatch",
        description="Detect API and webhook schema drift with zero configuration.")
    parser.add_argument("--version", action="version", version="driftwatch " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    record = sub.add_parser("record", help="save a schema baseline")
    record.add_argument("source", nargs="?", default="-",
                        help="URL, file path, or '-' for stdin (default: stdin)")
    record.add_argument("-o", "--output", required=True, help="baseline JSON path")
    record.add_argument("--ignore-path", action="append", default=[],
                        metavar="GLOB", help="ignore dotted path/glob (repeatable)")
    record.add_argument("--header", action="append", default=[], metavar="NAME: VALUE",
                        help="HTTP header; use env vars for secrets (repeatable)")
    record.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    record.add_argument("--json", action="store_true", help="machine-readable output")
    record.set_defaults(func=cmd_record)

    check = sub.add_parser("check", help="compare a source against a baseline")
    check.add_argument("targets", nargs="+",
                       help="[source] baseline.json (stdin used when source omitted)")
    check.add_argument("--ignore-path", action="append", default=[], metavar="GLOB")
    check.add_argument("--header", action="append", default=[], metavar="NAME: VALUE")
    check.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    check.add_argument("--json", action="store_true")
    check.set_defaults(func=lambda ns: _check(ns, "check"))

    diff = sub.add_parser("diff", help="compare two snapshot files")
    diff.add_argument("old")
    diff.add_argument("new")
    diff.add_argument("--ignore-path", action="append", default=[], metavar="GLOB")
    diff.add_argument("--json", action="store_true")
    diff.set_defaults(func=lambda ns: _check(ns, "diff"))
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if hasattr(args, "timeout") and (
                not math.isfinite(args.timeout) or args.timeout <= 0):
            raise DriftwatchError("--timeout must be a finite positive number")
        return int(args.func(args))
    except DriftwatchError as exc:
        print("driftwatch: error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    except RecursionError:
        print("driftwatch: error: input nesting exceeds supported depth",
              file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("driftwatch: error: interrupted", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
