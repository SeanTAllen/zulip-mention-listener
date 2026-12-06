## Handle large Codex events during Zulip forwarding

Codex can send large thread previews and command output while a session waits for Zulip notices. The launcher now reads these events in chunks on Linux, macOS, and Windows. On Linux and macOS, you can run the launcher without installing websocat or jq.

