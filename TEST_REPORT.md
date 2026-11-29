# DriftWatch — Test Report

Date: 2026-11-29. Environment: Python 3.14.9, Linux 6.8.0-124-generic, venv at `/home/tamim/Projects/six-repo-audit/.venv` (pytest 9.2.0, hypothesis 6.170.23, ruff 0.17.6, bandit 1.9.4, pip-audit 2.10.1).

## Commands and results

| Command | Result |
|---|---|
| `python -m unittest discover -v` (baseline commit) | 33 tests, OK |
| `python -m unittest discover -v` (final tree) | **45 tests, OK** in 14.2/15.6/19.0 s over three consecutive runs |
| `ruff check .` | 0 findings (project config) |
| `bandit -q -r driftwatch.py` | 1 medium (assessed false positive), 0 high |
| `pip-audit -r requirements-audit.txt` | No known vulnerabilities |
| `python -m build --wheel` | `driftwatch-0.1.1-py3-none-any.whl` built |
| `pip install --force-reinstall --no-deps dist/*.whl; driftwatch --version` | `driftwatch 0.1.1` |

## Adversarial coverage

- Valid/invalid/empty stdin, malformed JSON, BOM-prefixed JSON, Unicode keys and values, 10k-item arrays.
- Nesting bomb (2000 levels) for record and check; 250-level baseline tree.
- 8 corrupted baseline variants (wrong node type, missing type, wrong field container, missing items, unknown kind, non-bool nullability, non-list union types, null child kind).
- Invalid `--timeout` values: `-1`, `0`, `nan`, `inf`, `-inf`.
- Duplicate/idempotent records, 8 concurrent records to distinct paths, partial-failure preservation of an existing baseline.
- Property-based: 40 generated JSON structures round-tripped through record+check with zero breaking changes and no raw-value storage.
- Live local HTTP fixture: 200 JSON, type drift, HTTP 500, malformed JSON body, 0.2 s timeout, auth header, ignore path.

## Mutation testing (real runs, temporary copies)

- Mutation 1: `type_changed` severity changed from breaking to non-breaking → suite FAILED (2 tests killed it).
- Mutation 2: `validate_node` call removed → suite FAILED (8 subtests killed it).
- Both mutations were applied to scratch copies only; the repository source was not altered.

## Fixed defects

DW-1 nesting-bomb exit code, DW-2 corrupted-baseline crashes, DW-3 `ignore_paths` type confusion, DW-4 invalid timeouts, DW-5 documentation accuracy, DW-6 heterogeneous-array `merge()` KeyError (found by Hypothesis). See ENGINEERING_AUDIT.md for details and regression test names.

## Unresolved issues

None that block use. Residual risks are listed in SECURITY_AUDIT.md. Remote CI for the release commit had not yet run at the time this report was generated; see RELEASE_CHECKLIST.md for its status.
