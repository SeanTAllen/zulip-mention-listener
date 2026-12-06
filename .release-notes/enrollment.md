## Include the Zulip enrollment client

The release includes `bin/zulip-enroll` on Linux and macOS and `bin/zulip-enroll.exe` on Windows. Antigravity uses the packaged command. Existing installations keep their environment key and session bots. Enrollment requires OpenSSH. You can remove Python if nothing else uses it.

For a new environment, run `zulip-enroll setup user@host` with your registration server’s SSH login. Running `zulip-enroll setup` still uses `sean@pony-services`.
