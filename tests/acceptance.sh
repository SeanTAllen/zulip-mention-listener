#!/usr/bin/env bash
set -euo pipefail
command -v claude >/dev/null || { echo "Install Claude Code before running acceptance." >&2; exit 1; }
fixture=$(tests/realm/realm.sh up)
trap 'tests/realm/realm.sh down "$fixture"' EXIT
python3 tests/zulip_acceptance.py "$fixture"
python3 tests/claude_acceptance.py "$fixture"
