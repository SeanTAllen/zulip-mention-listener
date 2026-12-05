#!/usr/bin/env bash
set -euo pipefail
scripts=$(cd "$(dirname "$0")" && pwd)
version=$(cat VERSION)
release=$(git rev-parse HEAD)
body=$(mktemp)
changelog=$(mktemp)
bash "$scripts/check-release-tag.sh" announce > "$changelog"
cat .release-notes/next-release.md > "$body"
echo >> "$body"
cat "$changelog" >> "$body"

draft=$(gh release view "$version" --json isDraft --jq .isDraft)
if [[ $draft == true ]]; then
  [[ $(git rev-parse 'refs/tags/latest-release^{commit}') == "$release" ]]
  gh release edit "$version" --notes-file "$body" --draft=false --latest
fi

git fetch origin main
git switch --detach origin/main
notes=".release-notes/$version.md"
git show "$release:.release-notes/next-release.md" > "$body"
if [[ -e $notes ]]; then
  cmp "$body" "$notes"
else
  python3 - "$body" "$notes" <<'PY'
from pathlib import Path
import sys

published = Path(sys.argv[1]).read_bytes()
pending = Path(".release-notes/next-release.md")
current = pending.read_bytes()
if not current.startswith(published):
    sys.exit("Pending release notes changed before the announcement. Inspect them before retrying.")
Path(sys.argv[2]).write_bytes(published)
pending.write_bytes(current[len(published):])
PY
  git config user.name 'github-actions[bot]'
  git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
  git add "$notes" .release-notes/next-release.md
  git commit -m "Rotate release notes for $version"
  git push origin HEAD:refs/heads/main
fi
ref="refs/tags/announce-$version"
remote=$(git ls-remote --refs origin "$ref")
if [[ -n $remote ]]; then
  git push --force-with-lease="$ref:$release" origin ":$ref"
fi
