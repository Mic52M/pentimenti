#!/usr/bin/env bash
# Posts the report as a pull request comment, or updates the one pentimenti posted before.
set -eu
repo="${GITHUB_REPOSITORY:?}"
id=$(gh api "repos/$repo/issues/$PR/comments" --paginate --jq '.[] | select(.body | startswith("<!-- pentimenti -->")) | .id' | tail -1)
if [ -n "$id" ]; then
  gh api -X PATCH "repos/$repo/issues/comments/$id" -F body=@"$REPORT" >/dev/null
else
  gh api -X POST "repos/$repo/issues/$PR/comments" -F body=@"$REPORT" >/dev/null
fi
