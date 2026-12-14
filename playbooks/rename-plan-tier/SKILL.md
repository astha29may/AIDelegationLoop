---
name: rename-plan-tier
description: Rename a plan tier across code, templates and docs, then open a pull request. Use when a tier name changes.
---

# Rename a plan tier

## Inputs
Old name, new name, and the repository to change.

## Where tier names live
The source of truth is `locations` in `playbook.json`. Start there, and treat any file outside those locations as a place to check, not to assume.

## Steps
1. Run `scripts/find_name.py <repo> <old name>` and list every hit.
2. Change each hit except the allowed historical mentions (`allowed` in `playbook.json`).
3. Run `scripts/snapshot_test.sh <repo> <old name>`.
4. Open a pull request using `references/pr_template.md`.

## Done means
The checks in `checks.py` pass. Report their output, not a summary.

## Edge cases
Historical release notes (`CHANGELOG.md`) keep the old name.
