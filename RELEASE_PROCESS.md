# Release the listener

## Record changes

For a user-visible change, add the corresponding label to the PR before merge. Use `changelog - added`, `changelog - changed`, or `changelog - fixed`. Add a Markdown file under `.release-notes/` with a unique name. Use the PR title as a level-two heading and describe the change for users. After merge, the bots update `CHANGELOG.md` and append the note to `.release-notes/next-release.md`.

## Start a release

Use a checkout with push access to this repository. Wait for CI and both bots to finish on main. Check the unreleased changelog and the accumulated release notes. Choose a version with three numeric components. Start at `0.1.0` or higher. For each subsequent release, choose a version greater than the value in `VERSION`. The example below uses `0.1.0`.

```sh
git fetch origin main
git tag release-0.1.0 origin/main
git push origin refs/tags/release-0.1.0
```

The Release workflow checks that the trigger tag points to the tip of main. It sets the version in `VERSION` and the plugin manifest, dates the changelog, and saves the release notes in `.release-notes/0.1.0.md`. It tags that commit with the version and opens a new unreleased section on main.

CI builds and tests the tagged commit on Linux, macOS, and Windows for x64 and arm64. After all six builds pass, the workflow attaches the six archives to a draft GitHub Release, checks their SHA-256 digests, and publishes it. After publication, the workflow deletes the matching `release-X.Y.Z` trigger tag. The version tag remains on GitHub. Each archive contains the Claude plugin, the listener executable, and the runtime libraries it needs. Linux and macOS archives also contain the Codex and Antigravity launchers.

## Recover a release

If the workflow fails, inspect the failed job in GitHub Actions. After you fix a temporary runner or service failure, rerun the failed jobs. You can also rerun the whole workflow. It reuses the version tag after it checks that the tag belongs to this release. A retry can replace assets in an incomplete draft.

If main advances before the workflow prepares the release, check the new commits and their CI results. Start a release from the new tip of main with a fresh trigger tag and version. If the tagged code needs a fix, merge the fix and choose a new version.
