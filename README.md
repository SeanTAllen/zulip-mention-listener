# Zulip mention listener

This Claude Code plugin delivers a link when someone mentions your session's bot in Zulip. An idle Claude session can act on the link immediately. In a busy session, Claude finishes the current turn first.

## Start listening

Use Linux or WSL with Python 3.10 or later and an interactive Claude Code installation. The listener uses the Python standard library. For session enrollment, you also need the separate `zulip-enroll` helper configured for your Zulip service.

1. Start Claude from the checkout where you want to work. Give it the absolute path to **this plugin**. If you launch Claude from Codex, clear `CODEX_THREAD_ID` for this command so the helper enrolls the Claude session.

   ```sh
   env -u CODEX_THREAD_ID claude --plugin-dir /absolute/path/to/zulip-mention-listener
   ```

2. Inside that Claude session, ask Claude to run the helper with a display name for the bot.

   ```sh
   zulip-enroll "Compiler review"
   ```

3. In Zulip, select the bot by name in an @mention and send the message. If you send the first mention before the listener registers its queue, send a fresh mention after registration. Claude receives a line like this one.

   ```text
   Zulip mention: https://chat.example.org/#narrow/id/631
   ```

The plugin waits for enrollment, then registers for new messages. To listen again after exit, resume the same Claude session with the same plugin directory. Each run starts with a new Zulip event queue. Messages from before registration stay in Zulip.

### Listen from a shell

You can use a private Zulip bot profile directly. Use this option if you have a bot profile already or if you enrolled with `zulip-enroll --session`. That helper option creates a profile separate from the one for the Claude session. Run the executable from the plugin checkout and give it the path to the profile.

```sh
bin/zulip-mention-listener --profile /private/path/to/zuliprc
```

Wait for `Listening for Zulip mentions.` on standard error. The executable writes each notice to standard output. Press Ctrl-C to stop. The profile uses Zulip's INI format. Its `[api]` section contains `site`, `email`, and `key`. For `site`, use an HTTPS origin with a DNS name or IPv4 address and an optional port. Add `cert_bundle` with the path to a CA certificate bundle if your server uses a private CA.

## Which messages reach the session?

A new channel message or direct message must contain a personal @mention of the bot. A plain direct message does not qualify. The listener ignores silent mentions, group mentions, channel-wide mentions, and mentions inside quotes or code. It ignores edits, including edits that add a mention. Multiple mentions of the same bot in one message produce one notice. The listener reads the message text to identify the mention. It sends only the message link to the session.

After a connection failure, the listener retries from its last event on the same queue. If Zulip expires the queue, the listener emits a warning and opens a new queue. Check Zulip for messages missed during the gap. If Zulip refuses the API key, the listener reloads the profile and checks that the new key belongs to the same bot. If the key is unchanged, refresh enrollment and restart the listener.

## Run the tests

With Git, Make, Python 3.10 or later, and OpenSSL installed, you can run the fast tests from a fresh checkout.

```sh
git clone https://github.com/seantallen-org/zulip-mention-listener.git
cd zulip-mention-listener
make test
```

Run each test target from the plugin checkout. The tests use local credentials and a local model endpoint. You do not need a production Zulip profile or a model API token.

| Command | What it checks |
| --- | --- |
| `make test` | Python unit tests and command-line behavior. The enrollment helper test uses a local SSH stub. This one test skips if `zulip-enroll` is missing. |
| `make contract` | Runs the executable as a separate process against local fixtures. Use this fast suite to check a replacement implementation. |
| `make acceptance` | Starts a disposable Zulip 13.3 realm. Checks message filtering with real bots, then tests idle delivery, busy delivery, session isolation, exit, forced kill, and resume in two real Claude Code sessions. Removes the test realm on exit. |

For acceptance, also install Bash, curl, a local Docker engine with Compose 2.24.4 or later, and Claude Code 2.1.333 on your path. The realm needs `localhost.localdomain` to resolve to loopback and network access to download the Compose template and container images. To install the tested Claude Code version with npm, run `npm install -g @anthropic-ai/claude-code@2.1.333`.

See [the design](DESIGN.md) for the session profile convention, delivery rules, and test boundaries. The [Codex investigation](DESIGN.md#codex-investigation) includes a separate probe you can run to reproduce the queue behavior in Codex 0.171.0.
