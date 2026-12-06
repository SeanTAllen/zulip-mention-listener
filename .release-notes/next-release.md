## Handle large Codex events during Zulip forwarding

Codex can send large thread previews and command output while a session waits for Zulip notices. The launcher now reads these events in chunks on Linux, macOS, and Windows. On Linux and macOS, you can run the launcher without installing websocat or jq.

## Simplify Antigravity launcher requirements

On macOS, you can run `zulip-agy` with the system shell. On Linux, the launcher requires kernel 5.3 or later. You can remove the standalone `flock`, `setpriv`, and `timeout` tools if nothing else uses them. Keep the enrollment helper and the tools it requires.

On Windows, only `-h` and `--help` request help. The launcher accepts other single arguments as bot names.

