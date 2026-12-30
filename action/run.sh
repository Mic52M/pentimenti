#!/usr/bin/env bash
# Runs pentimenti for the GitHub Action. Writes the Markdown report to the job
# summary and to a file, and the exit code to the step outputs.
set -u
report="${RUNNER_TEMP:-/tmp}/pentimenti-report.md"
cmd=("${PENTIMENTI_PYTHON:-python}" -m pentimenti "${PENTIMENTI_BASE:-HEAD~1}")
[ -n "${PENTIMENTI_HEAD:-}" ] && cmd+=("$PENTIMENTI_HEAD")
for f in ${PENTIMENTI_SCENARIOS:-}; do cmd+=(-s "$f"); done
# shellcheck disable=SC2206
[ -n "${PENTIMENTI_ARGS:-}" ] && cmd+=($PENTIMENTI_ARGS)
case "${PENTIMENTI_FAIL_ON:-}" in
  "") ;;
  risk) cmd+=(--fail-on-risk) ;;
  change) cmd+=(--fail-on-change) ;;
  *) echo "pentimenti: fail-on must be risk or change, not '$PENTIMENTI_FAIL_ON'" >&2; echo "exit-code=2" >> "${GITHUB_OUTPUT:-/dev/null}"; exit 0 ;;
esac
cmd+=(--markdown)
# shellcheck disable=SC2206
[ -n "${PENTIMENTI_COMMAND:-}" ] && cmd+=(-- $PENTIMENTI_COMMAND)
# The head may be absent from a shallow clone.
git rev-parse -q --verify "${PENTIMENTI_BASE:-HEAD~1}^{commit}" >/dev/null || git fetch -q --depth=50 origin "${PENTIMENTI_BASE:-HEAD~1}" || true
echo "pentimenti: ${cmd[*]}"
"${cmd[@]}" > "$report"
code=$?
cat "$report"
if [ "$code" = 2 ] && [ ! -s "$report" ]; then
  printf 'pentimenti could not run. See the log of the "Run pentimenti" step.\n' > "$report"
fi
{ printf '<!-- pentimenti -->\n'; cat "$report"; } > "$report.tmp" && mv "$report.tmp" "$report"
[ -n "${GITHUB_STEP_SUMMARY:-}" ] && cat "$report" >> "$GITHUB_STEP_SUMMARY"
{ echo "exit-code=$code"; echo "report=$report"; } >> "${GITHUB_OUTPUT:-/dev/null}"
exit 0
