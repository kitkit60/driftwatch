# DriftWatch — Security Audit

Audit date: 2026-11-29. Scope: `driftwatch.py`, packaging, workflows, examples, tests.

## Automated checks (actual output)

- `bandit -q -r driftwatch.py`: 1 medium finding (B310 `urllib.urlopen`), 0 high. Assessed false positive: `load_source()` only calls `urlopen` after an explicit `http://`/`https://` prefix check; no `file:` or custom scheme is reachable. No shell execution, `eval`, `exec`, `pickle`, `yaml.load`, or `subprocess` in production code.
- `ruff check .` with project config (`E4,E7,E9,F,W`, target py39): **0 findings** on the final tree. The initial unconfigured run reported 96 style-only findings; none indicated a security defect and no mass rewrite was performed.
- `pip-audit -r requirements-audit.txt`: **No known vulnerabilities found**.
- Secret scan: no tokens, private keys, passwords or credential values found in tracked source, examples, workflows or git history; the only secret-like strings are test fixtures (`SUPERSECRETVALUE`) that are asserted never to leak. No secret was printed or transmitted during this audit.
- GitHub Actions: `permissions: contents: read` added to CI; `drift-check.yml` uses no publish permissions, no untrusted interpolation into `run:` blocks and no third-party actions (only `actions/checkout@v4`, `actions/setup-python@v5`, which are not SHA-pinned — residual supply-chain risk, low for a read-only CI job).

## Threat model and controls

| Threat | Control | Evidence |
|---|---|---|
| Secret leakage via headers | Only lowercased header *names* stored; values never logged | `test_snapshot_never_stores_values_or_header_secrets`, `test_http_error_message_does_not_leak_header_value` |
| Secret leakage via URL | Credentials, query values, fragments redacted before storage/printing | `test_sanitize_url_removes_credentials_and_query_values`, `test_url_error_is_sanitized` |
| Malicious JSON causing crash/misleading exit | Recursion guard, strict baseline validation, exit 2 on runtime errors | adversarial regression tests |
| Response exhaustion | 10 MB read cap, finite positive timeout validation | local HTTP fixture; timeout test |
| Unsafe temp files | `mkstemp` in destination dir + `os.replace` atomic write; partial failure leaves prior baseline intact | `test_partial_failure_does_not_replace_existing_baseline` |
| Injection / deserialization | `json` only; no shell, no pickle | source review |
| SSRF | Not a network service: only user-specified URLs are fetched; no auto-fetch from untrusted input | source review; documented limitation |

## Residual risks (not silently waived)

- **Low:** credentials embedded in a URL *path* are not redacted (`sanitize_url` handles userinfo/query/fragment only). Mitigation: pass credentials as headers; do not put them in paths.
- **Low:** a corrupted baseline that is still structurally valid JSON with valid node shapes can contain substitute field names and will be trusted; baselines must come from a trusted source. This is inherent to baseline-based drift detection.
- **Low:** action refs are tag-pinned, not SHA-pinned.
- **Informational:** no critical or high-severity security issue is unresolved.
