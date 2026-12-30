#!/usr/bin/env bash
# Puts the packages into a release: make_release.sh <output folder of store.py publish>
# Before the index names them, so that the editor never finds an entry without its packages.
set -euo pipefail
tag=$(cat "$1/release.txt")
# Left from a run that did not get to the index: the index does not name this version.
if gh release view "$tag" -R "$REPO" > /dev/null 2>&1; then
    gh release delete "$tag" -R "$REPO" --yes --cleanup-tag
fi
gh release create "$tag" -R "$REPO" --title "$tag" --latest=false \
    --notes "Built by the plugin store. Install it in the editor with Plugins -> Plugin Store." \
    "$1"/packages/*.zip
