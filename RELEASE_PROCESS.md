# Release the listener

## Record changes

For a user-visible change, add the corresponding label to the PR before merge. Use `changelog - added`, `changelog - changed`, or `changelog - fixed`. Add a Markdown file under `.release-notes/` with a unique name. Use the PR title as a level-two heading and describe the change for users. After merge, the bots update `CHANGELOG.md` and append the note to `.release-notes/next-release.md`.

## Start a release

Configure the repository Actions secret `RELEASE_TOKEN` with a fine-grained personal access token for this repository. Grant Contents read and write permission. Prepare and Release use this credential to push the tags that trigger the next workflow.

Wait for CI and both changelog bots to finish on main. Check the unreleased changelog and pending release notes. Choose a version greater than the current `VERSION`. To start 0.1.2, run:

```sh
git fetch origin main
git tag release-0.1.2 origin/main
git push origin refs/tags/release-0.1.2
```

1. **Prepare for a release** dates the changelog and sets the listener and plugin versions. It creates the annotated version tag and opens a new unreleased section on main. One atomic push updates main, creates the version tag, and deletes the preparation trigger.
2. **Release** starts from the version tag. It checks the changelog, builds and tests the six Linux, macOS, and Windows archives, uploads them to a draft GitHub Release, and verifies their digests. It moves the `latest-release` Git tag to the verified commit and pushes `announce-X.Y.Z`.
3. **Announce a release** publishes the draft on GitHub with the release notes and changelog entry. It saves the published notes on main as `.release-notes/X.Y.Z.md`, preserves notes added since tagging, and deletes the announcement trigger.

## Restart a stage

For a preparation failure, inspect the failed run and rerun it after fixing the cause. If main moved before preparation, start with a trigger at the new tip and a fresh version. Once the version tag exists, restart from that tag.

To start a fresh build from the same source, run:

```sh
gh workflow run release.yml --ref 0.1.2
```

The build replaces incomplete draft assets. After the announcement trigger exists, a repeat build leaves the verified assets in place. If the tagged source needs a code change before its assets are verified, merge the fix and start preparation with a new version. The pending notes carry forward. Once verified assets have an announcement trigger, finish that announcement before starting the next version.

To retry publication or finish release-note rotation with the existing assets, run:

```sh
gh workflow run announce-a-release.yml --ref 0.1.2
```

Run these commands from a checkout with GitHub Actions access. Substitute the version you are releasing.
