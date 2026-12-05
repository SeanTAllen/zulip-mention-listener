#!/usr/bin/env bash
set -euo pipefail
scripts=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
git init -q --bare "$work/origin"
git init -q -b main "$work/checkout"
cd "$work/checkout"
git remote add origin "$work/origin"
git config user.email test@example.org
git config user.name Test
mkdir .claude-plugin .release-notes
echo '{"version":"0.1.0"}' > .claude-plugin/plugin.json
echo 0.0.0 > VERSION
echo 'First release.' > .release-notes/next-release.md
cat > CHANGELOG.md <<'CHANGELOG'
# Change Log

## [unreleased] - unreleased

### Fixed


### Added

- First release

### Changed


CHANGELOG
git add .
git commit -qm Fixture
git push -q -u origin main
trigger=$(git rev-parse HEAD)
export GITHUB_OUTPUT="$work/output"
export GITHUB_REF_NAME=release-0.0.1
git tag "$GITHUB_REF_NAME"
if bash "$scripts/prepare-release.sh" 2>"$work/error"; then exit 1; fi
grep -F 'Choose a version above' "$work/error"
export GITHUB_REF_NAME=release-0.1.0
git tag -a "$GITHUB_REF_NAME" -m Trigger
git push origin "refs/tags/$GITHUB_REF_NAME"
git checkout -q --detach "$trigger"
bash "$scripts/prepare-release.sh"
test "$(git show 0.1.0:VERSION)" = 0.1.0
test "$(git show 0.1.0:.release-notes/next-release.md)" = 'First release.'
test -z "$(git ls-remote origin refs/tags/release-0.1.0)"
git show origin/main:CHANGELOG.md | grep -F '## [unreleased] - unreleased'
prepared=$(git rev-parse origin/main)
git checkout -q --detach "$trigger"
bash "$scripts/prepare-release.sh"
test "$(git rev-parse origin/main)" = "$prepared"

fresh_checkout() {
  git clone -q -b main "$work/origin" "$work/$1"
  cd "$work/$1"
  git checkout -q --detach 0.1.0
}
# Rehearse replacing an unbuildable version on an independent remote.
git clone -q --bare "$work/origin" "$work/superseded.git"
git clone -q -b main "$work/superseded.git" "$work/replacement"
(
  cd "$work/replacement"
  export GITHUB_REF_NAME=release-0.1.1
  git tag "$GITHUB_REF_NAME"
  git push origin "refs/tags/$GITHUB_REF_NAME"
  bash "$scripts/prepare-release.sh"
  test "$(git show 0.1.1:.release-notes/next-release.md)" = 'First release.'
  git checkout -q --detach 0.1.0
  if bash "$scripts/upload-release.sh" 2>"$work/error"; then exit 1; fi
  grep -F 'A newer release' "$work/error"
)
mkdir "$work/assets"
export GITHUB_REF=refs/tags/0.1.0
export store="$work/assets"
gh() {
  case "$2" in
    view)
      if [[ $5 == isDraft ]]; then
        cat "$store/state"
      else
        (cd "$store" && sha256sum zulip-*)
      fi ;;
    create) echo true > "$store/state" ;;
    upload)
      [[ $scenario != repeat-build ]] || return 1
      shift 3
      for asset in "$@"; do
        [[ $asset == --clobber ]] && continue
        cp "$asset" "$store/"
        if [[ $scenario == interrupted ]]; then return 1; fi
      done
      if [[ $scenario == corrupt ]]; then echo damaged >> "$store/$asset_name"; fi ;;
    edit)
      [[ $4 == --notes-file && $6 == --draft=false && $7 == --latest ]]
      cp "$5" "$store/body"
      echo false > "$store/state"
      if [[ $scenario == lost-reply ]]; then return 1; fi ;;
    *) return 1 ;;
  esac
}
export -f gh
export asset_name=zulip-mention-listener-0.1.0-macos-arm64.tar.gz
for scenario in interrupted corrupt complete repeat-build; do
  export scenario
  fresh_checkout "$scenario"
  bash "$scripts/check-release-tag.sh"
  mkdir downloads
  for target in linux-{x64,arm64}-musl macos-{x64,arm64} windows-{x64,arm64}; do
    ext=tar.gz
    if [[ $target == windows-* ]]; then ext=zip; fi
    echo "$target" > "downloads/zulip-mention-listener-$target-ponyc-1.$ext"
  done
  if [[ $scenario == complete || $scenario == repeat-build ]]; then
    bash "$scripts/upload-release.sh"
    test "$(cat "$store/state")" = true
  else
    if bash "$scripts/upload-release.sh"; then exit 1; fi
    test "$(cat "$store/state")" = true
  fi
done

test "$(git rev-parse origin/main)" = "$prepared"
git ls-remote --exit-code origin refs/tags/announce-0.1.0
git ls-remote --exit-code origin refs/tags/latest-release
(cd "$store" && sha256sum zulip-*) > "$work/digests"

fresh_checkout announce
git switch -q --detach origin/main
echo 'Next release.' >> .release-notes/next-release.md
git -c user.name=Test -c user.email=test@example.org commit -qam 'Notes for another release'
git push origin HEAD:refs/heads/main
git checkout -q --detach 0.1.0
export GITHUB_REF=refs/tags/announce-0.1.0
export scenario=lost-reply
if bash "$scripts/announce-release.sh"; then exit 1; fi
[[ $(cat "$store/state") == false ]]
git ls-remote --exit-code origin refs/tags/announce-0.1.0
fresh_checkout resume-publication
export scenario=complete
bash "$scripts/announce-release.sh"
[[ $(cat "$store/state") == false ]]
grep -F 'First release.' "$store/body"
grep -Fx -- '- First release' "$store/body"
! grep -Fq 'Next release.' "$store/body" || exit 1
test "$(git show origin/main:.release-notes/0.1.0.md)" = 'First release.'
test "$(git show origin/main:.release-notes/next-release.md)" = 'Next release.'
test -z "$(git ls-remote origin refs/tags/announce-0.1.0)"
announced=$(git rev-parse origin/main)
fresh_checkout retry-announcement
export GITHUB_REF=refs/tags/0.1.0
bash "$scripts/announce-release.sh"
test "$(git rev-parse origin/main)" = "$announced"
(cd "$store" && sha256sum -c "$work/digests")
