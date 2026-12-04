#!/usr/bin/env bash
set -euo pipefail
version=$(cat VERSION)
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
  cat ".release-notes/$version.md" > release-body.md
  echo >> release-body.md
  docker run --rm -v "$PWD:/work:ro" -w /work ghcr.io/ponylang/changelog-tool:0.5.3 \
    changelog-tool get "$version" >> release-body.md
  gh release create "$version" --draft --verify-tag --title "$version" --notes-file release-body.md
  draft=true
fi
if [[ $draft == false ]]; then
  echo "Release $version is already published."
  exit 0
fi
gh release upload "$version" "${assets[@]}" --clobber
gh release view "$version" --json assets --jq '.assets[] | "\(.digest | ltrimstr("sha256:"))  \(.name)"' | sort > published-assets
sha256sum "${assets[@]}" | sort | diff - published-assets
gh release edit "$version" --draft=false
