#!/usr/bin/env bash
# Fails if any template still contains the old name.
# Usage: snapshot_test.sh <repo_dir> <old name>
set -euo pipefail
repo="${1:?repo dir}"; old="${2:?old name}"
if [ -d "$repo/templates" ] && grep -rn --fixed-strings -- "$old" "$repo/templates"; then
  echo "snapshot test FAILED: old name found in templates" >&2
  exit 1
fi
echo "snapshot test passed"
