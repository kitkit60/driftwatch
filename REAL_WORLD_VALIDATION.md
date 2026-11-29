# DriftWatch — Real-World Validation

Date: 2026-11-29. All network tests used a local `http.server` fixture on 127.0.0.1; no external service was contacted.

## Clean installation

1. Created a fresh `venv` in a temporary directory.
2. `pip install driftwatch-0.1.1-py3-none-any.whl` (built from this tree).
3. `driftwatch --version` → `driftwatch 0.1.1`.
4. `record` from the local HTTP endpoint with `Authorization` header and `--ignore-path` → exit 0, status `ok`.
5. `check` of the same endpoint → exit 0, status `safe`.
6. `check` with `name` changed from string to integer → exit 1, `breaking_count = 1`.

## Error paths (local fixture)

| Scenario | Exit | Observed |
|---|---|---|
| HTTP 500 | 2 | `error: HTTP 500 for http://127.0.0.1:<port>/error` |
| Malformed JSON body | 2 | `error: invalid JSON in ...` |
| Server sleeps 2 s, `--timeout 0.2` | 2 | returned in 0.37 s with `TimeoutError` |

## Performance (single run, this machine, not a guarantee)

- 10,000 array items: record completed in 0.28 s; resulting baseline 777 bytes; no raw values present.
- Full 44-test suite: 27.9 s (dominated by subprocesses and 40 Hypothesis examples).

## Runtime matrix

- Verified locally: Python 3.10.12 (`/usr/bin/python3.10`) and 3.14.9 (audit venv), Linux x86_64.
- Configured CI matrix: 3.9 on ubuntu-24.04, 3.11/3.12/3.13 on ubuntu-latest. The pre-fix commit `1439ec5` had a green CI run (`46170572873`); the release commit's run status is recorded in RELEASE_CHECKLIST.md.
- Not verified locally: 3.9, 3.11, 3.12, 3.13, Windows/macOS, pipx and uv execution. These are covered only by the declared CI matrix or remain unverified; no compatibility claim is made beyond the evidence above.

## Deterministic simulated vs real integration

All functional checks above used a real local HTTP server (real sockets, real `urllib` path) with synthetic fixtures. No live third-party API was used and no simulated network layer replaced `urllib`.
