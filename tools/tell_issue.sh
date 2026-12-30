#!/usr/bin/env bash
# Answers the issue NUMBER of REPO as store.py says: tell_issue.sh <output folder>
set -euo pipefail
if [ -f "$1/comment.md" ]; then
    gh issue comment "$NUMBER" -R "$REPO" --body-file "$1/comment.md"
fi
if [ -f "$1/close.txt" ]; then
    gh issue close "$NUMBER" -R "$REPO" --reason "$(cat "$1/close.txt")"
fi
