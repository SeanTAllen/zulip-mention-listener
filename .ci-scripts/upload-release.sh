#!/usr/bin/env bash
set -euo pipefail
version=$(cat VERSION)
[[ $(git show origin/main:VERSION) == "$version" ]] || {
  echo "A newer release has entered preparation." >&2
  exit 1
}
assets=()
for target in linux-{x64,arm64}-musl macos-{x64,arm64} windows-{x64,arm64}; do
  ext=tar.gz
  if [[ $target == windows-* ]]; then ext=zip; fi
  archive=(downloads/zulip-mention-listener-"$target"-ponyc-*."$ext")
  [[ ${#archive[@]} == 1 && -s ${archive[0]} ]] || { echo "Expected one nonempty archive for $target." >&2; exit 1; }
  asset="zulip-mention-listener-$version-$target.$ext"
  mv "${archive[0]}" "$asset"
  assets+=("$asset")
done

if ! draft=$(gh release view "$version" --json isDraft --jq .isDraft); then
  gh release create "$version" --draft --verify-tag --title "$version" --notes ""
  draft=true
fi
if [[ $draft == false ]]; then
  echo "Release $version is already published."
  exit 0
fi
# Once the announcement tag exists, a fresh build must leave the verified assets in place.
announce="refs/tags/announce-$version"
if git show-ref --verify --quiet "$announce"; then
  [[ $(git rev-parse "$announce^{commit}") == "$(git rev-parse HEAD)" ]]
  exit 0
fi
gh release upload "$version" "${assets[@]}" --clobber
gh release view "$version" --json assets --jq '.assets[] | "\(.digest | ltrimstr("sha256:"))  \(.name)"' | sort > published-assets
sha256sum "${assets[@]}" | sort | diff - published-assets
if git rev-parse --verify --quiet refs/tags/latest-release >/dev/null; then
  git merge-base --is-ancestor "refs/tags/latest-release^{commit}" HEAD
fi
latest=$(git rev-parse --verify --quiet refs/tags/latest-release || true)
git push --atomic --force-with-lease="refs/tags/latest-release:$latest" origin \
  HEAD:refs/tags/latest-release "HEAD:refs/tags/announce-$version"
