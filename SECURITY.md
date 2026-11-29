# Security Policy — DriftWatch

## Supported versions

Fixes are applied to the latest patch release. `v0.1.0` is superseded by `v0.1.1`.

## Reporting

Report vulnerabilities privately through GitHub Security Advisories for this repository. Do not open a public issue for an unpatched vulnerability. Include reproduction steps and the affected version.

## Scope notes

DriftWatch is a local CLI: it fetches only URLs supplied by the operator and stores no raw JSON values. Do not place credentials in URL paths; pass them as headers. Review baselines before committing if field names are sensitive.
