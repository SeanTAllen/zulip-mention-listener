#!/usr/bin/env bash
set -euo pipefail

fail() { echo "$*" >&2; exit 1; }

version=${GITHUB_REF_NAME#release-}
number='(0|[1-9][0-9]*)'
[[ $GITHUB_REF_NAME == release-* && $version =~ ^$number\.$number\.$number$ ]] || fail "Expected release-X.Y.Z. Got $GITHUB_REF_NAME."
trigger=$(git rev-parse 'HEAD^{commit}')
trigger_ref="refs/tags/$GITHUB_REF_NAME"
tag="refs/tags/$version"

git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'

if git show-ref --verify --quiet "$tag"; then
  release=$(git rev-parse "$tag^{commit}")
  [[ $(git rev-parse "$release^") == "$trigger" ]] || fail "Version tag $version belongs to another commit."
  [[ $(git show "$release:VERSION") == "$version" ]] || fail "Version tag and VERSION disagree."
  git merge-base --is-ancestor "$release" origin/main || fail "Version tag $version is outside main."
else
  [[ $trigger == "$(git rev-parse origin/main)" ]] || fail "Release tag must point to current main."
  [[ $(git rev-parse "$trigger_ref^{commit}") == "$trigger" ]] || fail "Release trigger moved."
  trigger_oid=$(git rev-parse "$trigger_ref")
  previous=$(cat VERSION)
  if git show-ref --verify --quiet "refs/tags/announce-$previous"; then
    fail "Finish announcing $previous first."
  fi
  plugin=$(jq -er .version .claude-plugin/plugin.json)
  [[ $version != "$previous" && $(printf '%s\n' "$previous" "$plugin" "$version" | sort -V | tail -1) == "$version" ]] ||
    fail "Choose a version above $previous and at least $plugin."
  pending=$(find .release-notes -name '*.md' ! -name next-release.md ! -regex '.*/[0-9]+\.[0-9]+\.[0-9]+\.md')
  [[ -z $pending ]] || fail "Release notes still need aggregation: $pending"

  changelog() {
    docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work \
      ghcr.io/ponylang/changelog-tool:0.5.3 changelog-tool "$@"
  }
  changelog verify
  changelog release "$version" -e
  changelog get "$version" > /dev/null
  printf '%s\n' "$version" > VERSION
  jq --arg version "$version" '.version = $version' .claude-plugin/plugin.json > plugin.tmp
  mv plugin.tmp .claude-plugin/plugin.json
  git add CHANGELOG.md VERSION .claude-plugin/plugin.json
  git commit -m "Release $version"
  release=$(git rev-parse HEAD)
  git tag -a "$version" -m "Version $version"
  changelog unreleased -e
  git add CHANGELOG.md
  git commit -m "Open the changelog for the next release"
  git push --atomic --force-with-lease="$trigger_ref:$trigger_oid" origin HEAD:refs/heads/main "$tag" ":$trigger_ref"
fi
