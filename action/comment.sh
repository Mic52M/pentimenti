#!/usr/bin/env bash
# Posts the report as a pull request comment, or updates the one pentimenti posted before.
# A refused comment does not fail the job: pull requests from forks get a read-only token,
# and the report is in the job summary anyway.
set -u
repo="${GITHUB_REPOSITORY:?}"
warn() {
  echo "::warning::pentimenti could not comment on the pull request ($1). The report is in the job summary."
  exit 0
}
ids=$(gh api "repos/$repo/issues/$PR/comments" --paginate --jq '.[] | select(.body | startswith("<!-- pentimenti -->")) | .id' 2>&1) \
  || warn "reading comments: $(echo "$ids" | tail -1)"
id=$(echo "$ids" | tail -1)
if [ -n "$id" ]; then
  out=$(gh api -X PATCH "repos/$repo/issues/comments/$id" -F body=@"$REPORT" 2>&1) || warn "$(echo "$out" | tail -1)"
else
  out=$(gh api -X POST "repos/$repo/issues/$PR/comments" -F body=@"$REPORT" 2>&1) || warn "$(echo "$out" | tail -1)"
fi
