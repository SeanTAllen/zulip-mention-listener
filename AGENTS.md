# Working on the listener

Use `bin/zulip-mention-listener` as the executable in the plugin configuration and in process-level tests.

Run `make test` for the Python implementation. Run `make contract` for behavior visible through the executable. Keep contract tests independent of the implementation language. Use `make acceptance` to check delivery in real Zulip and Claude Code sessions. See the [test prerequisites](README.md#run-the-tests).

## Writing style

When writing new prose, write in ASD-STE100 Simplified Technical English. Write one idea per sentence, in the active voice and the present tense. Use each technical term in one meaning only, and use the same word for the same thing every time. Say "start the worker" rather than "worker startup should be initiated".
