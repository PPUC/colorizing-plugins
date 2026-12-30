#!/usr/bin/env bash
# Runs a command that may change plugins/ and pushes the change.
#
# Usage: push_index.sh <output folder> <command...>, with commit.txt in the output folder when
# there is something to push. BEFORE_PUSH, a script run with the output folder before that.
set -euo pipefail
out=$1
shift
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for attempt in 1 2 3 4 5; do
    "$@"
    [ -f "$out/commit.txt" ] || exit 0
    if [ "$attempt" = 1 ] && [ -n "${BEFORE_PUSH:-}" ]; then
        "$BEFORE_PUSH" "$out"
    fi
    git add -A plugins
    git commit -q -F "$out/commit.txt"
    if git push -q origin HEAD:main; then
        exit 0
    fi
    # Something else was published meanwhile: again, on top of it. The packages are the same
    # each time, byte by byte, so the release stays right.
    git fetch -q origin main
    git reset -q --hard origin/main
done
exit 1
