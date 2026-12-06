## Simplify Antigravity launcher requirements

On macOS, you can run `zulip-agy` with the system shell. On Linux, the launcher requires kernel 5.3 or later. You can remove the standalone `flock`, `setpriv`, and `timeout` tools if nothing else uses them. Keep the enrollment helper and the tools it requires.

On Windows, only `-h` and `--help` request help. The launcher accepts other single arguments as bot names.
