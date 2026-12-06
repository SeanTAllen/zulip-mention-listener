## Simplify Codex launcher requirements

The release includes native launchers for Codex and Antigravity. You can start Codex on macOS without installing Bash or Python for the launcher. On Linux, the launcher requires kernel 5.3 or later. On Linux, the Codex launcher no longer requires Bash, `setsid`, or `setpriv`. On Windows, only the Antigravity enrollment helper still requires Python.

On Windows, use `-h` or `--help` for Codex launcher help. The launcher rejects abbreviated help flags and extra arguments on help commands. Use ASCII hexadecimal digits when you type a saved conversation ID.

For example, replace `zulip-codex.exe --he` with `zulip-codex.exe --help`.
