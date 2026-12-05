#!/usr/bin/env bash
set -euo pipefail

version=$(cat VERSION)
[[ $GITHUB_REF_NAME == "release-$version" && -n $TRIGGER_OID ]]
ref="refs/tags/$GITHUB_REF_NAME"
remote=$(git ls-remote --refs origin "$ref")
if [[ -n $remote ]]; then
  git push --force-with-lease="$ref:$TRIGGER_OID" origin ":$ref"
fi
