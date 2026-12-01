# How a mention reaches a session

The executable starts in `cmd/`. The Pony code in `listener/` reads the profile, manages the Zulip queue, and checks each event for a personal mention. The C code in `native/` calls libcurl for HTTPS requests and passes HTML start and end tags from the libxml2 SAX parser to Pony. A separate thread in the C code detects when the monitor's output pipe closes during a blocking call.

## Session and profile

Claude Code starts one monitor per session from [the monitor configuration](monitors/monitors.json). The monitor runs `bin/zulip-mention-listener --claude`. The enrollment helper and the listener independently locate the same profile. Both take the SHA-256 digest of the UTF-8 string `claude:<session-id>` and use its lowercase hexadecimal form in the path below.

```text
~/.config/pony-zulip/sessions/<digest>/zuliprc
```

The session ID comes from `CLAUDE_CODE_SESSION_ID`. Two Claude sessions in the same checkout can therefore use different bots. The monitor waits for the file if Claude starts before enrollment. Closing the monitor's output pipe ends the listener, including while it waits for enrollment or a Zulip event.

The executable also accepts `--profile PATH` for immediate use with a bot profile. Its diagnostic mode, `--codex THREAD_ID`, waits for the profile with the digest of `codex:<thread-id>`. That mode prints notices to its caller. The Codex probe supplies its own delivery mechanism.

## Event queue

The listener fetches `GET /api/v1/users/me` to confirm the profile belongs to a bot and get its numeric user ID. It verifies the HTTPS certificate and refuses redirects. It registers a Zulip queue for new message events with the `is:mentioned` filter and rendered message content. Registration supplies the queue ID and starting event ID. The listener uses these values to poll `GET /api/v1/events`.

Zulip's mention flags also cover messages that should produce no personal notice. For each new message, the listener requires the `mentioned` flag and a rendered `span` with the `user-mention` class and the bot's exact `data-user-id`. It excludes silent mentions and descendants of `blockquote`, `pre`, and `code`. One matching span is enough. The listener constructs the link from the profile's site and the numeric message ID. It flushes one notice line to standard output.

Claude Code consumes that line as a monitor event. An idle session can start a turn. If a turn is active, Claude queues the event until the turn ends. In the acceptance test, a local model echoes the link from the event. The test checks both sessions' transcripts to confirm which session processed the link and when. In a separate hosted-model run, Claude Code 2.1.333 replied with the exact link without a tool call.

## Interrupted delivery

The listener advances the event cursor after each event, including events it filters out. It skips event IDs at or below the cursor. A temporary connection or server failure triggers a retry on the same queue with the same cursor. Retry delays start at one second and double to 30 seconds. A longer retry interval from Zulip takes precedence.

If Zulip rejects an expired queue, the listener emits a warning and registers again. It suppresses repeated gap warnings until a poll succeeds. A new queue can miss messages from the gap. The listener keeps the queue and cursor only in memory, so starting a new process also starts a new queue.

If Zulip returns HTTP 401, the listener reads the profile again. The site and bot email must match, and the key must change. Before the next poll, the listener checks that the new key identifies the original bot user ID. A successful refresh preserves the queue and cursor. A fatal error goes to standard error. In either session mode the listener also writes the error to standard output so the session can report it.

## Test boundaries

`make test` builds the listener and runs its PonyTest suite. It also runs the Python process tests against the compiled executable. When the enrollment helper is installed, a separate test checks that the helper and listener use the same profile paths.

Use `make contract` to check the executable's command-line behavior against local fixtures. Both `make contract` and `make acceptance` use the executable already in the checkout.

Use `make acceptance` to test behavior that requires a real server or terminal client. The realm test sends direct and channel messages. It compares each emitted link with the expected URL. It then uses the recipient bot's credentials to fetch the message by ID through the Zulip API. The Claude test starts two sessions in one checkout, enrolls one after startup, and holds each busy in turn. It checks that the other session still receives a mention. After a clean exit and a forced kill, it resumes both sessions. It checks that each receives fresh mentions, that neither receives mentions sent during its absence, and that the killed session does not replay its pending mention. See [the test commands](README.md#run-the-tests).

### Test a replacement executable

Set `candidate` to the absolute path of your prebuilt executable. These commands install it in a temporary checkout, run both suites against it, and remove the checkout on exit.

```sh
(
  set -e
  candidate=/absolute/path/to/your/zulip-mention-listener
  checkout=$(mktemp -d)
  trap 'rm -rf -- "$checkout"' EXIT
  git clone https://github.com/seantallen-org/zulip-mention-listener.git "$checkout"
  cd "$checkout"
  install -D -m 755 "$candidate" bin/zulip-mention-listener
  make contract
  make acceptance
)
```

## Codex investigation

Codex 0.171.0 can keep processing a thread after its terminal closes. The probe runs the listener in diagnostic mode and submits each notice with `codex queue --thread THREAD_ID --message NOTICE`. It starts a local model endpoint and tests two configurations.

| Configuration | With the terminal open | After a forced kill |
| --- | --- | --- |
| Ordinary Codex terminal (`stock`) | The idle thread acknowledged its mention. | The thread acknowledged a new mention before manual resume. The startup and resume hooks reported the same thread ID. |
| Two terminals on a private app server (`shared`, using `--remote`) | Each thread received only its own mentions. Each busy thread finished its current turn before it processed its queued mention. | The app server processed a pending mention and a new mention sent after the kill. The reattached terminal accepted a human prompt in the original thread without another `SessionStart` event. |

To repeat these observations, use the [realm prerequisites](README.md#run-the-tests), the native Codex CLI package, Bubblewrap (`bwrap`), and Python 3.14 for compressed model requests. Run the probe from the repository root in a subshell so the exit trap removes the realm.

```sh
(
  set -e
  fixture=$(tests/realm/realm.sh up)
  trap 'tests/realm/realm.sh down "$fixture"' EXIT
  python3.14 tests/codex_probe.py "$fixture"
)
```

Earlier experiments outside this probe established the following limits.

- In a run without the managed daemon that bypassed hook trust checks, a mention sent after exit first appeared on manual resume.
- In a hosted GPT-6.2 Sol run through a shared server, the thread replied with the exact Zulip link.
- Marking a notice with queue metadata allowed its deletion before manual resume while preserving a queued human prompt. When the notice came first, Codex started processing it before the resume hook could delete it.
- In a `turn/start` experiment, a human started a turn after the client observed the thread was idle. Codex added the notice to the active turn.

A live Codex adapter needs to bind delivery to an attached terminal, expire pending notices when that terminal closes, and preserve human turns. The current diagnostic mode lets a developer test delivery separately from Zulip filtering.
