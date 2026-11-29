# Contributing to DriftWatch

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e '.[dev]'
```

## Checks before opening a PR

```bash
python -m ruff check .
python -m unittest discover -v
python -m pip_audit -r requirements-audit.txt
```

Add a regression test for every bug fix. Keep the module stdlib-only at runtime; dev dependencies are isolated in the `dev` extra. Never add credentials or live endpoints to tests — use local fixtures. No destructive Git operations, no force pushes, and do not rewrite existing tags or releases.

See SECURITY.md for reporting vulnerabilities.
