## Handle larger Codex messages on Linux and macOS

The Codex launcher now uses a 1 MiB receive buffer. Previously, websocat dropped messages larger than its 64 KiB buffer. If it dropped the event that identified the Codex thread, the listener could miss enrollment for that session.
