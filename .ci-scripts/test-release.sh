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
test "$(git show 0.1.0:.release-notes/0.1.0.md)" = 'First release.'
git show origin/main:CHANGELOG.md | grep -F '## [unreleased] - unreleased'
git checkout -q --detach "$trigger"
: > "$GITHUB_OUTPUT"
bash "$scripts/prepare-release.sh"
grep -Fx "source=$(git rev-parse '0.1.0^{commit}')" "$GITHUB_OUTPUT"
export TRIGGER_OID
TRIGGER_OID=$(git rev-parse "$GITHUB_REF_NAME")
grep -Fx "trigger_oid=$TRIGGER_OID" "$GITHUB_OUTPUT"

git checkout -q --detach 0.1.0
mkdir downloads "$work/assets"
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
      shift 3
      for asset in "$@"; do
        [[ $asset == --clobber ]] && continue
        cp "$asset" "$store/"
        if [[ $scenario == interrupted ]]; then return 1; fi
      done
      if [[ $scenario == corrupt ]]; then echo damaged >> "$store/$asset_name"; fi ;;
    edit) echo false > "$store/state" ;;
    *) return 1 ;;
  esac
}
export -f gh
export asset_name=zulip-mention-listener-0.1.0-macos-arm64.tar.gz
for scenario in interrupted corrupt complete; do
  export scenario
  for target in linux-{x64,arm64}-musl macos-{x64,arm64} windows-{x64,arm64}; do
    ext=tar.gz
    if [[ $target == windows-* ]]; then ext=zip; fi
    echo "$target" > "downloads/zulip-mention-listener-$target-ponyc-1.$ext"
  done
  if [[ $scenario == complete ]]; then
    bash "$scripts/publish-release.sh"
    test "$(cat "$store/state")" = false
  else
    if bash "$scripts/publish-release.sh"; then exit 1; fi
    test "$(cat "$store/state")" = true
  fi
done

ref="refs/tags/$GITHUB_REF_NAME"
git push --force origin "HEAD:$ref"
if bash "$scripts/remove-release-trigger.sh"; then exit 1; fi
git ls-remote --exit-code origin "$ref"
git push --force origin "$ref:$ref"
bash "$scripts/remove-release-trigger.sh"
bash "$scripts/remove-release-trigger.sh"
test -z "$(git ls-remote origin "$ref")"
git ls-remote --exit-code origin refs/tags/0.1.0
