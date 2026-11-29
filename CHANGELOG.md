# Changelog

All notable changes to this project are documented here. Versions follow semantic versioning.

## 0.1.1 — 2026-11-29

### Fixed
- Deeply nested JSON input no longer crashes with a traceback and exit code 1; it is a runtime error (exit 2).
- Corrupted or structurally invalid baseline snapshots are rejected with exit 2 instead of crashing during comparison.
- Arrays whose elements have different field sets no longer crash with `KeyError` during schema merging (found by property-based testing).
- `ignore_paths` in a baseline is validated as a list of strings.
- `--timeout` must be a finite positive number.

### Added
- Adversarial and property-based regression suite (12 new tests, 45 total).
- Project lint configuration, least-privilege CI permissions, wheel build/install verification and dependency audit in CI.
- ENGINEERING_AUDIT.md, SECURITY_AUDIT.md, TEST_REPORT.md, REAL_WORLD_VALIDATION.md, RELEASE_CHECKLIST.md, CONTRIBUTING.md, SECURITY.md.

## 0.1.0 — 2026-11-28

- Initial release: zero-config schema drift CLI and GitHub Action.
