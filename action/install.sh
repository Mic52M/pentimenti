#!/usr/bin/env bash
# Installs pentimenti for the GitHub Action. A project whose packages are in an environment of its own (uv, poetry) is left
# as it is: pentimenti gets another one, made with the same Python. Otherwise it goes where `python` is, as actions/setup-python
# set it up.
set -eu
cwd=$(printf '%s ' "${PENTIMENTI_ARGS:-}" | sed -nE 's/^(.* )?--cwd[ =]([^ ]+) .*$/\2/p')
own=""
for d in "${VIRTUAL_ENV:-}" "${cwd:-.}/.venv" .venv */.venv; do
  if [ -n "$d" ] && [ -x "$d/bin/python" ]; then own="$d/bin/python"; break; fi
done
if [ -z "$own" ]; then
  python -m pip install --quiet "$GITHUB_ACTION_PATH"
  python=python
else
  home="${RUNNER_TEMP:-/tmp}/pentimenti-env"
  python="$home/bin/python"
  if command -v uv >/dev/null; then
    uv venv --quiet --clear --python "$own" "$home"
    uv pip install --quiet --python "$python" "$GITHUB_ACTION_PATH"
  else
    "$own" -m venv --clear "$home"
    "$python" -m pip install --quiet "$GITHUB_ACTION_PATH"
  fi
  echo "The project's packages are in $own. pentimenti is in $home."
fi
echo "python=$python" >> "${GITHUB_OUTPUT:-/dev/null}"
