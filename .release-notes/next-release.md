## Handle large Codex events during Zulip forwarding

Codex can send large thread previews and command output while a session waits for Zulip notices. The launcher now reads these events in chunks on Linux, macOS, and Windows. On Linux and macOS, you can run the launcher without installing websocat or jq.

## Simplify Antigravity launcher requirements

On macOS, you can run `zulip-agy` with the system shell. On Linux, the launcher requires kernel 5.3 or later. You can remove the standalone `flock`, `setpriv`, and `timeout` tools if nothing else uses them.

On Windows, only `-h` and `--help` request help. The launcher accepts other single arguments as bot names.

## Simplify Codex launcher requirements

The release includes native launchers for Codex and Antigravity. You can start Codex on macOS without installing Bash or Python for the launcher. On Linux, the launcher requires kernel 5.3 or later. On Linux, the Codex launcher no longer requires Bash, `setsid`, or `setpriv`.

On Windows, use `-h` or `--help` for Codex launcher help. The launcher rejects abbreviated help flags and extra arguments on help commands. Use ASCII hexadecimal digits when you type a saved conversation ID.

For example, replace `zulip-codex.exe --he` with `zulip-codex.exe --help`.

## Include the Zulip enrollment client

The release includes `bin/zulip-enroll` on Linux and macOS and `bin/zulip-enroll.exe` on Windows. Antigravity uses the packaged command. Existing installations keep their environment key and session bots. Enrollment requires OpenSSH. You can remove Python if nothing else uses it.

For a new environment, run `zulip-enroll setup user@host` with your registration server’s SSH login. Running `zulip-enroll setup` still uses `sean@pony-services`.

## Start Windows listeners from another drive

The Zulip listener now starts in Claude Code and Antigravity sessions when the working directory is on another drive or at the root of your home drive.

The Claude Code monitor also removes stale session records when Windows confirms that the owner has exited, even if another program holds a handle to that process.

## Ship only the required Windows DLLs

The Windows download now includes six DLLs. Both architectures omit the unused OpenSSL legacy provider and two unused Microsoft runtime DLLs. Keep the remaining DLLs beside the executables when you extract the archive.

## Keep a session’s Zulip bot when moving to another machine

After restoring a conversation on a new machine, use `zulip-enroll --import-profile USER_ID < private-zuliprc` to keep its bot and subscriptions. The command verifies the bot with Zulip. The launcher reuses the saved profile when you restart the session.

