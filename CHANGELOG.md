# Change Log

All notable changes to this project will be documented in this file. This project adheres to [Semantic Versioning](http://semver.org/) and [Keep a CHANGELOG](http://keepachangelog.com/).

## [unreleased] - unreleased

### Fixed


### Added


### Changed


## [0.3.1] - 2026-12-18

### Fixed

- Resume Zulip delivery on the next prompt after Claude Code pauses it during login ([PR #50](https://github.com/SeanTAllen/zulip-mention-listener/pull/50))

## [0.3.0] - 2026-12-10

### Fixed

- Start Windows listeners from another drive ([PR #38](https://github.com/SeanTAllen/zulip-mention-listener/pull/38))

### Added

- Include the Zulip enrollment client in listener releases ([PR #36](https://github.com/SeanTAllen/zulip-mention-listener/pull/36))
- Keep a session’s Zulip bot when moving to another machine ([PR #46](https://github.com/SeanTAllen/zulip-mention-listener/pull/46))

### Changed

- Handle large Codex events during Zulip forwarding ([PR #33](https://github.com/SeanTAllen/zulip-mention-listener/pull/33))
- Simplify Antigravity launcher requirements ([PR #34](https://github.com/SeanTAllen/zulip-mention-listener/pull/34))
- Simplify Codex launcher requirements ([PR #35](https://github.com/SeanTAllen/zulip-mention-listener/pull/35))
- Ship only the required Windows DLLs ([PR #40](https://github.com/SeanTAllen/zulip-mention-listener/pull/40))

## [0.2.0] - 2026-12-05

### Fixed

- Restore Zulip delivery after switching Claude conversations ([PR #22](https://github.com/SeanTAllen/zulip-mention-listener/pull/22))

### Added

- Deliver channel-wide Zulip mentions ([PR #18](https://github.com/SeanTAllen/zulip-mention-listener/pull/18))
- Deliver replies from followed Zulip topics ([PR #23](https://github.com/SeanTAllen/zulip-mention-listener/pull/23))
- Include the Codex and Antigravity launchers in Windows releases ([PR #24](https://github.com/SeanTAllen/zulip-mention-listener/pull/24))

## [0.1.2] - 2026-12-05

### Added

- Add macOS launchers for Codex and Antigravity ([PR #14](https://github.com/SeanTAllen/zulip-mention-listener/pull/14))

## [0.1.1] - 2026-12-04

### Changed

- Install the listener from one release archive ([PR #12](https://github.com/SeanTAllen/zulip-mention-listener/pull/12))

## [0.1.0] - 2026-12-04

### Added

- Download the listener for Linux, macOS, and Windows ([PR #8](https://github.com/SeanTAllen/zulip-mention-listener/pull/8))
- Deliver mentions to Codex ([PR #6](https://github.com/SeanTAllen/zulip-mention-listener/pull/6))
- Deliver mentions to Antigravity CLI ([PR #7](https://github.com/SeanTAllen/zulip-mention-listener/pull/7))
- Deliver replies in topics where the session bot has posted ([PR #10](https://github.com/SeanTAllen/zulip-mention-listener/pull/10))
- Deliver Zulip mentions to Claude Code ([PR #1](https://github.com/SeanTAllen/zulip-mention-listener/pull/1))

