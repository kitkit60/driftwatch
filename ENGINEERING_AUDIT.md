# DriftWatch — Engineering Audit

Commit audited: `1439ec53b2841533b61fb0967e7d2bc5b3d8686b` (baseline), then working tree at v0.1.1 preparation.
Audit date: 2026-11-29. Method: source reading, black-box CLI runs, local HTTP fixtures, property-based and mutation testing.

## Feature inventory

| Advertised capability | Implementation | Entry point | Verification | Classification |
|---|---|---|---|---|
| Record structural JSON snapshot from stdin/file/URL | `driftwatch.py:load_source`, `infer_data`, `make_snapshot` | `record` CLI | unittest (33 baseline + adversarial), clean-wheel HTTP fixture | IMPLEMENTED_AND_VERIFIED |
| No raw values stored | `infer_data` only emits kind/type/nullability | all snapshot writes | property test over 40 generated JSON values + 10k-item fixture | IMPLEMENTED_AND_VERIFIED |
| Breaking/non-breaking classification | `compare`, `result_payload` | `check`, `diff` | unit tests + black-box exit-code tests + mutation test | IMPLEMENTED_AND_VERIFIED |
| Ignore paths with globs and array normalization | `is_ignored`, `infer_data` | `--ignore-path` | unit tests, HTTP fixture | IMPLEMENTED_AND_VERIFIED |
| Baseline integrity/version validation | `load_snapshot`, `validate_node` | `check`, `diff` | 8 corrupted-baseline regression cases | IMPLEMENTED_AND_VERIFIED (after fix) |
| Header handling and secret redaction | `parse_headers`, `sanitize_url` | `--header` | unit tests; no header values in snapshots or errors | IMPLEMENTED_AND_VERIFIED with documented limitation (path segments are not redacted) |
| Exit codes 0/1/2 | `main`, `cmd_record`, `_check` | all commands | black-box subprocess tests | IMPLEMENTED_AND_VERIFIED (after fix) |
| GitHub Actions integration | `.github/workflows/drift-check.yml` | workflow | fixture-based workflow runs on remote: success | IMPLEMENTED_AND_VERIFIED |
| Python 3.9+ support | stdlib-only module | packaging | local 3.10/3.14 runs; remote CI matrix 3.9/3.11/3.12/3.13 | IMPLEMENTED_AND_VERIFIED |
| 10 MB response cap / timeout | `load_source` | URL source | local fixture: 500, malformed JSON, 0.2 s timeout all exit 2 | IMPLEMENTED_AND_VERIFIED |

## Confirmed defects and repairs

1. **DW-1 (high):** deeply nested JSON raised an uncaught `RecursionError` and exited `1`, which CI interprets as breaking drift instead of a runtime error. Fixed by catching `RecursionError` in `main` (exit 2, no traceback). Regression: `test_deeply_nested_record_is_runtime_error_not_drift`, `test_deeply_nested_current_payload_is_runtime_error`.
2. **DW-2 (high):** corrupted baseline schema nodes (non-dict node, missing scalar type, string object fields, unknown kind, bad nullability/union types) raised uncaught exceptions with exit 1. Fixed with `validate_node()` called from `load_snapshot()`. Regression: `test_corrupt_baseline_nodes_are_runtime_errors`, `test_oversized_baseline_tree_is_rejected`.
3. **DW-3 (medium):** `ignore_paths` in a baseline could be a non-list; it was silently interpreted one character at a time. Fixed by type validation in `load_snapshot()`. Regression: `test_invalid_ignore_paths_type_is_rejected`.
4. **DW-4 (low):** `--timeout` accepted negative, zero, NaN and infinities. Fixed by finite-positive validation in `main`. Regression: `test_invalid_timeouts_are_rejected`.
5. **DW-5 (low):** README advertised a fixed test count and lacked documentation of the new failure modes; updated.
6. **DW-6 (high, found by Hypothesis):** `merge()` tested field names against the schema-node dict instead of its `fields` map. Any array whose elements had different field sets (e.g. `[{"": null}, {}]`) crashed with `KeyError`, exit 1. Fixed by resolving `left_fields`/`right_fields` first and testing membership there. Regression: `test_heterogeneous_array_items_merge_without_crash` plus the property test.

## Non-defects / accepted design

- `unknown` is deliberately permissive for null-first and empty-array-first samples; this prevents false alarms and is documented.
- Mixed scalar types in one array become a union rather than drift; documented.
- `Bandit B310` on `urlopen` is a false positive for this CLI: the scheme is restricted to `http://`/`https://` immediately before the call, and the URL is supplied by the operator. SSRF exposure is limited to the operator's own invocation; see SECURITY_AUDIT.md.

## Known limitations

- Structural drift only; no field-rename detection, value semantics, or pagination awareness.
- URL path segments are not redacted; do not place credentials in paths.
- A single HTTP response per check; authentication/pagination/rate limits are the caller's responsibility.
- Field *names* are stored; review baselines from sensitive schemas before committing.
