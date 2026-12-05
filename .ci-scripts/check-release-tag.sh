#!/usr/bin/env bash
set -euo pipefail
version=$(cat VERSION)
number='(0|[1-9][0-9]*)'
[[ $version =~ ^$number\.$number\.$number$ ]]
[[ $GITHUB_REF == "refs/tags/$version" ||
   ( ${1:-} == announce && $GITHUB_REF == "refs/tags/announce-$version" ) ]]
[[ $(git rev-parse "refs/tags/$version^{commit}") == "$(git rev-parse HEAD)" ]]
git merge-base --is-ancestor HEAD origin/main
[[ $(jq -er .version .claude-plugin/plugin.json) == "$version" ]]
docker run --rm -v "$PWD:/work:ro" -w /work ghcr.io/ponylang/changelog-tool:0.5.3 \
  changelog-tool get "$version"
