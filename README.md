# driftwatch

Zero-config CLI & GitHub Action to catch silent API & webhook schema drift before production breaks.

Point it at a URL, a JSON file, or a piped webhook payload. It records a structural snapshot — never raw values — and exits `1` only when the shape genuinely breaks. No spec files, no YAML, no dependencies.

## Install

```bash
pipx install .                 # isolated CLI install
uvx --from . driftwatch --help # run without installing (or from a Git URL)
python3 -m pip install .       # plain pip
python3 driftwatch.py --help   # single-script mode, zero install
```

Requires Python 3.9+ (standard library only). CI verifies 3.9 on
`ubuntu-24.04` and 3.11, 3.12 and 3.13 on `ubuntu-latest`; setup-python has no
Python 3.9 build for the Ubuntu 26.04 image used by `ubuntu-latest`.

## Quick start

Record a baseline from a live endpoint:

```bash
driftwatch record https://api.example.com/v1/orders \
  -o baseline.json \
  --header "Authorization: Bearer $API_TOKEN" \
  --ignore-path 'meta.request_id' \
  --ignore-path 'items.*.timestamp'
```

```
driftwatch: recorded /home/you/project/baseline.json (1274 bytes)
  ignored paths: items.*.timestamp, meta.request_id
```

Check the same endpoint in CI:

```bash
driftwatch check https://api.example.com/v1/orders baseline.json --json
```

```json
{
  "breaking_count": 0,
  "changes": [],
  "command": "check",
  "exit_code": 0,
  "non_breaking_count": 0,
  "status": "safe"
}
```

Check an async webhook without a server — pipe it straight in:

```bash
cat payload.json | driftwatch check baseline.json
```

```
driftwatch: DRIFT — 1 breaking change(s), 1 non-breaking
  + customer.middle_name: null-only field removed
  ! items: field removed
```

Compare two stored snapshots directly:

```bash
driftwatch diff old.json new.json
```

## Exit codes

| Code | Meaning | CI behaviour |
|------|---------|--------------|
| `0`  | Safe — no breaking drift | pass |
| `1`  | Breaking drift detected | fail the job |
| `2`  | Runtime error (bad JSON, missing file, network failure) | fail the job with an error message |

`--json` on every command produces machine-readable output with the same `exit_code`.

## What is considered drift

Snapshots contain inferred structure only: `scalar` (`string`, `integer`, `number`, `boolean`), `array`, `object`, `union`, and `unknown`. No values are stored.

- **Breaking:** removed non-null field, changed scalar type (`string` → `integer`), object/array/scalar kind change, disjoint union types.
- **Non-breaking:** added field, `integer` → `number` widening, nullability changes, `null`/empty-array (`unknown`) resolving into a real type, null-only field removal.
- **Unknown is permissive:** a first snapshot with `items: []` or `middle_name: null` records `unknown`, so real data appearing later cannot create a false alarm.
- Mixed scalar types inside one array are merged into a `union` instead of being flagged as drift.

`--ignore-path` uses dotted fnmatch globs. Array indices are normalized to `*`, so `items.*.timestamp` matches `items.0.timestamp`. Ignoring every child of an object drops that object from the snapshot entirely. Ignore rules recorded in a baseline are applied again on every check.

## Secrets and safety

- Header **values are never written to snapshots, logs, or error messages** — only lowercased header names are stored.
- URL credentials, query values and fragments are redacted before a source URL is stored or printed. Credentials in a URL **path** are not redacted — pass them as headers instead.
- Fetched responses are capped at 10 MB; non-UTF-8 responses are runtime errors. `--timeout` must be a finite positive number.
- Use environment variables in shell (`--header "Authorization: Bearer $API_TOKEN"`); driftwatch never reads your environment for credentials on its own.

## GitHub Actions

A tested, ready-to-copy example lives at [`.github/workflows/drift-check.yml`](.github/workflows/drift-check.yml). It runs against the synthetic fixtures in `examples/` so it passes out of the box. Replace the check step with your own endpoint to use it for real:

```yaml
- name: Check live API schema
  run: |
    curl -sS "$API_URL" -H "Authorization: Bearer $API_TOKEN" > payload.json
    python driftwatch.py check payload.json baseline.json
```

Store tokens as GitHub Actions secrets, never in the baseline file.

## Development

```bash
python3 -m pip install -e '.[dev]'   # dev extras: hypothesis, ruff
python3 -m unittest discover -v     # 45 tests: inference, drift, secrets, exit codes, CLI, adversarial, property-based
python3 -m ruff check .
```

## Limitations

- Detects structural/type drift only, not value semantics, field renames (recorded as remove + add), or meaning changes.
- A single sample cannot prove nullability; `unknown` is deliberately permissive until more data is seen.
- HTTP checks fetch one response; authentication, pagination and rate limits are the caller's responsibility.
- Snapshots are plain JSON and should be reviewed before committing if the source contains sensitive field *names*.

## Need 24/7 hosted monitoring & Slack alerts?

This CLI is deliberately local and stateless. Scheduled polling, shared drift history, and Slack/PagerDuty routing are not implemented here — they are the natural next layer for teams that need always-on visibility.

## Project documentation

- [Engineering audit](ENGINEERING_AUDIT.md) — feature inventory, verified/unverified classification, defects and repairs
- [Security audit](SECURITY_AUDIT.md) — SAST, dependency audit, secret review, threat model and residual risks
- [Test report](TEST_REPORT.md) — commands, counts, adversarial and mutation results
- [Real-world validation](REAL_WORLD_VALIDATION.md) — clean install, local HTTP fixtures, performance
- [Changelog](CHANGELOG.md), [Release checklist](RELEASE_CHECKLIST.md), [Contributing](CONTRIBUTING.md), [Security policy](SECURITY.md)

## License

MIT — see [LICENSE](LICENSE).
