# DriftWatch — Release Checklist

## Versioning decision

`v0.1.0` already exists (tag `a415796707c7120a4e0e2f5bc28f43c6c222a4f0`, published 2026-11-28, no assets) and must not be overwritten. The fixes in this audit are backward-compatible repairs, so the next version is **v0.1.1** (patch), not a new v0.1.0 and not a minor bump.

## Gates

| Gate | Status | Evidence |
|---|---|---|
| Clean working tree before changes | PASS | Phase Zero baseline: no modifications, no stash, no unpushed commits |
| Existing work preserved | PASS | All edits are additive/targeted; no destructive Git operations |
| Implementation audit | PASS | ENGINEERING_AUDIT.md |
| 45 tests pass | PASS | `python -m unittest discover -v` (final tree), 3 consecutive green runs |
| Lint / SAST / dependency audit | PASS | ruff 0; bandit 0 high / 1 assessed false positive; pip-audit clean |
| Mutation testing | PASS | 2/2 mutants killed |
| Clean install from built wheel | PASS | fresh venv, wheel installed, CLI verified |
| Live local HTTP fixture | PASS | REAL_WORLD_VALIDATION.md |
| Documentation set complete | PASS | this file plus ENGINEERING_AUDIT, SECURITY_AUDIT, TEST_REPORT, REAL_WORLD_VALIDATION, README, CHANGELOG, CONTRIBUTING, SECURITY |
| CI green on the exact release commit | PASS | run `46208478636`, all 4 matrix jobs success on `3740be49f63304bf418e9502c51debce73a236cb` |
| Tag v0.1.1 points to release commit | PASS | `git rev-parse v0.1.1^{}` = `3740be49f63304bf418e9502c51debce73a236cb` |
| GitHub Release published with artifacts and checksums | PASS | https://github.com/kitkit60/driftwatch/releases/tag/v0.1.1 (wheel, sdist, SHA256SUMS) |
| Clean install from published artifact | PASS | fresh venv, downloaded wheel, `driftwatch 0.1.1`, record/check exercised; `sha256sum -c SHA256SUMS` OK for both assets |

## Final status (provisional)

**PRODUCTION READY** as of 2026-11-29: all functional, security, integration, packaging, CI and published-artifact gates pass. No unresolved critical or high-severity security issue. Residual low-risk items are documented in SECURITY_AUDIT.md.
