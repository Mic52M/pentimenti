#!/bin/sh
# Builds a throwaway repository with the two versions and runs pentimenti on them.
# Needs pentimenti, pytest, fastapi, httpx and sqlalchemy in the Python you run it with:
#   PYTHON=.venv/bin/python examples/agent-claims/run.sh
set -e
PYTHON=${PYTHON:-python3}
# The script moves to a throwaway repository below, so a relative path to Python is made absolute first
case "$PYTHON" in */*) PYTHON="$(cd "$(dirname "$PYTHON")" && pwd)/$(basename "$PYTHON")" ;; esac
command -v "$PYTHON" >/dev/null || { echo "run.sh: no Python at $PYTHON" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
repo=$(mktemp -d)
trap 'rm -rf "$repo"' EXIT
cd "$repo"
git init -q
git config user.name demo && git config user.email demo@example.com
cp "$here/base/app.py" app.py && git add app.py && git commit -qm "Shop API"
cp "$here/head/app.py" app.py && git commit -qam "Require an API token on /orders and /live

Requests to /orders and the /live WebSocket without the token are now
refused with 401. Nothing else changes."
cp "$here/test_claims.py" .
# Two claims are not met, so pentimenti exits with 1: that is the expected outcome here
status=0
"$PYTHON" -m pentimenti HEAD~1 HEAD -s test_claims.py -- "$PYTHON" -m pytest -q -p no:cacheprovider || status=$?
[ "$status" -le 1 ] || exit "$status"
