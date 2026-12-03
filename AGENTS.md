# Working on the listener

Use `bin/zulip-mention-listener` as the executable in the plugin configuration and in process-level tests. On Windows, use the `.exe` suffix for the executable.

Use `make build` to compile the listener. Run `make test` for PonyTest and the Python process tests. Keep contract tests independent of the implementation language. Run `make contract` to check the existing executable against local fixtures. Run `make acceptance` to check that executable in real Zulip and Claude Code sessions. See the [test prerequisites](README.md#run-the-tests). For the Codex launcher, run the [two-terminal acceptance test](README.md#test-the-codex-launcher).

For Antigravity CLI, run the [Antigravity acceptance test](README.md#test-antigravity-cli).

## Writing style

When writing new prose, write in ASD-STE100 Simplified Technical English. Write one idea per sentence, in the active voice and the present tense. Use each technical term in one meaning only, and use the same word for the same thing every time. Say "start the worker" rather than "worker startup should be initiated".
