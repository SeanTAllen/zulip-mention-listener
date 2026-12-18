# How a mention reaches a session

The executable starts in `cmd/`. The Pony code in `listener/` reads the profile, manages the Zulip queue, and checks each event for a mention or a topic reply. The C code in `native/` calls libcurl for HTTPS requests and passes HTML start and end tags from the libxml2 SAX parser to Pony. A separate thread in the C code detects when the monitor's output pipe closes during a blocking call.

## What the archives contain

Each x64 and arm64 archive has the same four commands. The listener contains the Pony runtime and application code. The other three executables start that same program in Codex, Antigravity or enrollment mode. They capture literal arguments before the Pony runtime consumes its own flags. On Unix they also record whether the caller ignores `SIGPIPE`. On Windows they preserve the console and establish the process job before they start the listener.

| File or dependency | Operation and reason it remains |
| --- | --- |
| `.claude-plugin/plugin.json`, `hooks/hooks.json`, `monitors/monitors.json` | Claude Code reads the plugin identity, session hook configuration and persistent monitor command before it starts Pony. The monitor format takes a shell command. The shell expands the installation path and replaces itself with the listener. The Windows plugin uses Git Bash for that command. |
| `bin/zulip-listener.ps1` (Windows) | The optional PowerShell profile defines functions in the current shell. They distinguish an interactive invocation from a pipeline and preserve the caller’s arguments. A child executable cannot install functions or change the path in its parent shell. |
| `LICENSE` | Supplies the terms for distributing this project. |
| Claude Code, Codex or Antigravity CLI | The selected host owns the session. Claude starts the monitor, Codex accepts notices on its private app server, and Antigravity delivers a system notification through its agent API. A separate Pony process cannot insert a turn into the host on its own. |
| OpenSSH `ssh` and `ssh-keygen` | Enrollment uses the configured SSH client for interactive registration and the pinned broker connection. The key utility creates the Ed25519 key and derives its public key. A replacement would have to implement the user's SSH configuration, interactive authentication, host checks and key format. A listener started with an existing profile goes straight to Zulip. |
| libcurl, OpenSSL and libxml2 | Libcurl performs verified HTTPS and connects the Codex worker to a private Unix or loopback socket. Pony handles the WebSocket protocol. OpenSSL supplies cryptographic digests and TLS operations. Libxml2 parses rendered HTML. The next section describes the proxy, trust and parser behavior a replacement would need. |

**Linux.** The four ELF files link statically. The archive needs no shared-library loader. The kernel supplies sockets, process-group control, file locks and process observation. HTTPS uses the installed CA certificates or a configured CA bundle. The launchers use Linux 5.3 or later for process file descriptors.

**macOS.** The entries use `libSystem`. The listener also uses the system libcurl and libxml2. The build links its OpenSSL libraries statically. These system libraries and the platform trust settings come with macOS. Homebrew supplies build tools for maintainers.

**Windows.** The release bundles `libcurl.dll`, `libssl-3-<arch>.dll`, `libcrypto-3-<arch>.dll`, `libxml2.dll`, `libz.dll` and `vcruntime140.dll`. Libcurl imports zlib for compression. The Microsoft runtime supplies functions that the compiled listener and libraries import. Removing either dependency would require rebuilding the libraries that import it. Windows supplies the Universal CRT and APIs for networking, certificates, process jobs, console I/O and file permissions. The embedded UTF-8 manifest selects the code page before the listener starts.

The native adapters also watch the output pipe while HTTPS blocks, check process identity, lock binding records and write a complete notice under the same lock. The enrollment store checks directory ownership and access controls and replaces private files under lock. Ordinary buffered writes and path-based permission checks cannot preserve those guarantees across processes. The launcher adapters use process groups, process handles and Windows jobs so forced termination also stops descendants. The following sections describe the policy that Pony applies to those operations.

## HTTPS and HTML

Pony selects the HTTPS proxy and CA settings for each request. A profile CA file replaces the default CA file and clears the CA directory. Without a profile CA, a nonempty `SSL_CERT_FILE` replaces the default file and a nonempty `SSL_CERT_DIR` replaces the default directory. Libcurl keeps its default for each setting the environment leaves empty or unset. On Windows, the listener requests the native CA store when the profile supplies no CA file and both environment settings are empty or unset.

The listener reads `https_proxy` first. If that variable is absent, it reads `HTTPS_PROXY`. An empty value disables the proxy. Libcurl applies its host bypass rules.

When the headers end, libcurl provides the HTTP status to Pony. Pony reads successful responses and rate-limit responses. It also reads a bad-request body when polling or fetching history. Other HTTP errors go to the session without waiting for a body. A progress callback checks the active Claude binding while libcurl waits. All callbacks finish before the request returns.

The curl adapter uses the installed headers to pair each variadic option with its C argument type and to identify certificate errors. It owns the curl handle and header list for the duration of the request. The OpenSSL callback accepts an EOF-delimited response when the peer omits the TLS close notification. Libcurl still checks any declared length. The Pony HTTP client can send CONNECT. Using it here would require negotiating TLS with the origin on the established proxy tunnel. It would also require implementing trust-store selection and low-speed timeouts.

Libxml2 parses rendered HTML and supplies start and end tags. Pony reads the attribute pairs during the start callback and checks the mention classes and user ID. The native adapter initializes the SAX handler from the installed headers and releases the parser after checking its error status. This keeps the parser's structure layout out of Pony. Replacing libxml2 would require implementing its handling of character references, malformed markup and omitted closing tags.

## Session and profile

Claude Code starts one monitor per interactive Claude process from [the monitor configuration](monitors/monitors.json). The monitor runs `bin/zulip-mention-listener --claude`. The plugin’s session hooks record the active conversation for that process. The monitor discards its pending request and registers a fresh queue when the active conversation changes. The enrollment command and the listener locate the same profile. Both take the SHA-256 digest of the UTF-8 string `claude:<session-id>` and use its lowercase hexadecimal form in the path below.

```text
~/.config/pony-zulip/sessions/<digest>/zuliprc
```

The session ID comes from `CLAUDE_CODE_SESSION_ID`. Two Claude sessions in the same checkout can therefore use different bots. The monitor waits for the file if Claude starts before enrollment. Closing the monitor's output pipe ends the listener, including while it waits for enrollment or a Zulip event.

Each Claude process has a binding file named for its PID and birth time. The hooks and monitor open the same file. A hook takes an exclusive lock before it reads the record. It writes a new generation and the profile digest when it selects a session. It writes a new generation and a dash when it clears the binding. Both updates use the same descriptor. A monitor keeps the full record it selected. It compares the current record with its saved copy during a pending HTTPS request and before it writes a notice. The check and the complete nonblocking pipe write share one lock. A full pipe makes the monitor release the lock before it retries. A hook can switch sessions while the output reader is stalled.

If `SessionEnd` clears the active binding during `/login` and no `SessionStart` follows, the listener stays paused until the next prompt. The `UserPromptSubmit` hook checks the binding under the same lock. Only a valid record with a dash permits the hook to select the conversation from `CLAUDE_CODE_SESSION_ID`. An empty file has no prior selection. A prompt leaves an active selection and its event queue intact. The hook ignores the text of the prompt.

When a prompt restores a paused binding or Claude resumes a conversation, the hook checks the same profile paths as the monitor. If the profile is missing, the hook returns a `systemMessage` for the user. The monitor waits for enrollment. The hook never copies a bot profile between conversations.

Pony parses the records, chooses the active profile, and decides when to remove a stale binding. Linux supplies the process birth time in procfs. On macOS and Windows, native calls read the OS process information. Hooks and monitors from different releases lock the same binding file. Unix uses `flock` and Windows locks the first byte. Replacing the file would separate the lock held by a running monitor from the lock used by a new hook. The pipe writer uses OS nonblocking writes because buffered output can finish after the hook switches sessions.

The executable also accepts `--profile PATH` for immediate use with a bot profile. With `--codex THREAD_ID`, it waits for the profile with the digest of `codex:<thread-id>`. It prints notices to its caller. Both the Codex launcher and the diagnostic probe use this mode.

## Enrollment

The packaged `zulip-enroll` command runs the listener’s Pony enrollment client. Setup uses the caller’s OpenSSH configuration to register the environment’s Ed25519 public key. The registration service returns the broker address and host key. A separate SSH connection pins that host key and presents only the environment key. The client verifies the environment and Zulip site before it saves the endpoint. OpenSSH supplies host verification, SSH agent support, and interactive authentication for the setup connection.

Each broker enrollment has a random capability. The client saves it before contacting the broker. A retry uses the same capability even if the first reply was lost. The client verifies the returned identity before replacing the private profile. Setup and session locks use the same files and OS locking operations as the previous client.

An imported session has a private profile with a verified numeric bot ID. It has no broker capability. Import checks the credentials with the configured site's `users/me` endpoint under the session lock. It saves the profile and ID in one atomic replacement. Later enrollment returns that profile. The listener checks the saved ID before registering and after a credential refresh.

## Codex launcher

`bin/zulip-codex` starts a private Codex app server for each terminal. The server uses the caller's Codex home. On Linux and macOS, the terminal connects through a Unix socket in a private directory. On Windows, it connects through a loopback socket with a bearer token. Two terminals can use the same checkout and Codex settings while listening for different bots.

The Pony worker subscribes to the server's thread events before the terminal starts. For a new session, the worker takes the ID from the first user thread the terminal creates. For `resume UUID`, it waits for the server to report the requested thread as idle or active. It then starts the listener for that ID. The worker keeps the same ID for the life of the terminal.

The worker submits each notice to the selected thread over its private WebSocket connection. It uses `thread/queue/add`, the same request as `codex queue`. It reads notice text from the listener’s output pipe. The listener polls Zulip in a separate process so the worker can read Codex events during a long poll. The worker gives the listener permission to write one notice at a time. The worker reads large events in chunks and retains the fields it needs for thread selection and acknowledgments. The worker waits for a reply before submitting the next notice. If the server rejects a request or the reply times out, the worker stops forwarding without retrying. It reports forwarding failures and listener warnings on standard error. The server stays available to the terminal if forwarding stops.

The launcher entry points preserve literal arguments before the Pony runtime reads its own options. The Windows entry point puts itself in a kill-on-close Job Object before it starts the listener. Windows closes the job when the entry point exits. The terminal keeps its console and returns its exit status to the shell.

On Unix, the launcher executes the terminal in the foreground process. A detached guardian owns the private directory. It watches the foreground process and the private server group leader with Linux process file descriptors or macOS kqueue. When either exits, the guardian sends `SIGTERM` to the group. It gives the processes two seconds to exit, sends `SIGKILL`, reaps the group leader, and removes the socket and directory. The leader's PID stays reserved until the final signal. If Codex itself requires `SIGKILL`, an inactive socket and lock can remain in its per-user daemon directory. Zulip messages sent while the listener is down stay in Zulip. Codex can process a notice it already accepted after the terminal exits or when the user resumes the thread.

## Antigravity CLI

Antigravity starts `bin/zulip-agy` as a daemon through its `run_command` tool. The daemon takes a lock for the conversation before it runs `zulip-enroll --session "antigravity:<conversation UUID>"`. This prevents a second daemon from enrolling or listening for the same conversation at the same time. The helper returns the private profile path. The daemon reads that profile and registers its own Zulip event queue.

For each notice, the daemon calls `agentapi send-message` with its own conversation ID and the notice. The command uses the credentials that Antigravity supplies to `run_command`. Antigravity delivers the notice as a system notification. The URL appears briefly in local process arguments. The daemon writes queue warnings to standard error. It waits up to 20 seconds for each send. If it cannot confirm delivery, it reports the failure and stops.

A separate process supervises each enrollment or delivery command. The daemon holds the conversation lock while it listens. On Unix, each supervisor retains the lock until it stops the helper group. Unix uses `flock`. Windows locks the first byte of the same file its previous launcher used. Each external command has a separate process group on Unix or a Job Object on Windows. The supervisor stops the remaining processes in that group or job when the command ends or the daemon exits. These OS operations cover forced termination, when the daemon cannot run its cleanup code.

Antigravity can deliver a waiting notice at the next model step in the same turn. The acceptance test holds a model response open while the other conversation acknowledges its own mention. When the test releases the response, the model calls a tool. Antigravity includes the waiting mention with the tool result. [Test Antigravity CLI](README.md#test-antigravity-cli)

Exiting the terminal stops the listener. A notice that Antigravity already accepted can remain in the conversation. Resuming the conversation and starting the daemon again opens a new queue for the same bot.

## Event queue

The listener fetches `GET /api/v1/users/me` to confirm the profile belongs to a bot and get its numeric user ID. It verifies the HTTPS certificate and refuses redirects. It checks the feature level at `GET /api/v1/server_settings`. On Zulip 10.0 or later it registers a queue with a nonblocking `GET /api/v1/events` and processes any events returned at registration. This registration method bypasses the bot’s default event channel, which could otherwise exclude personal mentions in direct messages or other channels. The queue receives new messages with rendered content across the bot’s subscriptions. On earlier servers it registers the original mention-only queue with `POST /api/v1/register`. The listener uses the queue ID and event cursor to poll `GET /api/v1/events`.

Zulip's mention flags also cover messages that should produce no personal notice. For a personal mention, the listener requires the `mentioned` flag and a rendered `span` with the `user-mention` class and the bot's exact `data-user-id`. It excludes silent mentions and descendants of `blockquote`, `pre`, and `code`. One matching span is enough. The listener constructs the link from the profile's site and the numeric message ID. In profile, Claude, and Codex modes, it flushes one notice line to standard output. Antigravity receives the link through its own command.

The listener skips messages from the bot itself. On Zulip 10.0 or later, a channel message with the recipient flag `stream_wildcard_mentioned` produces one mention notice. For each remaining channel message without a qualifying mention, it checks for an earlier post by the bot. It calls `GET /api/v1/messages` with the bot's numeric sender ID and the `with` filter for the new message ID. Zulip resolves that ID to its current conversation. The query requests one message before the new message ID and excludes the new message. A match produces one topic reply notice. If the history query returns no messages, the listener requests the new message by ID with the `is:followed` filter. A match delivers the same notice. Zulip applies the current bot account’s follow preference at lookup time. The listener skips the notice if the message has been deleted or the bot has lost access. It retains the rest of the event batch while a lookup is pending.

Claude Code consumes each notice as a monitor event. An idle session can start a turn. If a turn is active, Claude queues the event until the turn ends. In the acceptance test, a local model echoes the link from the event. The test checks both sessions' transcripts to confirm which session processed the link and when. In a separate hosted-model run, Claude Code 2.1.333 replied with the exact link without a tool call.

## Interrupted delivery

The listener advances the event cursor after each event, including events it filters out. It skips event IDs at or below the cursor. A temporary connection or server failure triggers a retry on the same queue with the same cursor. Retry delays start at one second and double to 30 seconds. A longer retry interval from Zulip takes precedence.

If Zulip rejects an expired queue, the listener emits a warning and registers again. It suppresses repeated gap warnings until a poll succeeds. A new queue can miss messages from the gap. The listener keeps the queue and cursor only in memory, so starting a new process also starts a new queue.

If Zulip returns HTTP 401, the listener reads the profile again. The site and bot email must match, and the key must change. Before the next poll, the listener checks that the new key identifies the original bot user ID. A successful refresh preserves the queue and cursor. A fatal error goes to standard error. In Claude and Codex modes the listener also writes the error to standard output so the session can report it.

## Test boundaries

`make test` builds the listener and runs its PonyTest suite. It also runs the Python process tests against the compiled executable. The enrollment tests register a disposable environment, resume sessions, and check that both listeners authenticate with the saved profiles.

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
  git clone https://github.com/SeanTAllen/zulip-mention-listener.git "$checkout"
  cd "$checkout"
  install -D -m 755 "$candidate" bin/zulip-mention-listener
  make contract
  make acceptance
)
```

## Codex investigation

Before adding the launcher, we tested what happens to a notice that Codex 0.171.0 accepts through `codex queue --thread THREAD_ID --message NOTICE`. The thread could process the notice after its terminal closed. The launcher permits that behavior.

The probe sends a mention to a bot in a disposable Zulip realm. It submits the link from the listener to the bot's Codex thread. A local model echoes the link so the probe can count the notice and its acknowledgement in the transcript. See the [hosted transcript check](https://github.com/SeanTAllen/zulip-mention-listener/actions/runs/46772368664). To reproduce the results, [run the Codex probe](README.md#run-the-codex-probe).

### Ordinary Codex terminal

The idle thread acknowledged its notice within five seconds. The probe killed the terminal with `SIGKILL` and sent another mention. The thread acknowledged the second notice before manual resume. The startup and resume hooks reported the same thread ID as the transcript.

### Two terminals on a private app server

The probe started two `codex --remote` terminals in the same checkout. It connected both to one private app server. Each terminal had its own thread and bot.

**While both terminals were open.** After the probe read an idle state, it started a human turn and held the model response open. It then sent a mention to each bot. The idle thread acknowledged its notice while the other thread was busy. The busy thread processed its notice in a separate turn after the human turn ended. The probe repeated the check with the roles reversed. Each notice and its acknowledgement appeared once in the intended thread.

**After both terminals closed.** The probe queued a notice behind a human turn in each thread. It closed one terminal with `/exit` (status 0) and killed the other with `SIGKILL`. With both terminals closed, it sent a new mention to each bot and released the two model responses. Each thread processed both its pending notice and its new notice once before either terminal resumed.

**Queued human input.** Before the kill, the probe entered a human prompt with Tab. Codex displayed it in the terminal's queue preview. The server queue did not contain the prompt before the kill. The prompt never appeared in either transcript through the check after resume. A second human prompt submitted with `codex queue` appeared once in the transcript before resume.

**After manual resume.** Both terminals reattached to their original threads without a second `SessionStart` hook. Each thread acknowledged a human prompt and its own fresh notice. Each fresh notice appeared once. After resume, each transcript still contained one copy of the notice pending at close and one copy of the notice sent after close.

Codex stores input from `codex queue` in a queue for the thread. The terminal keeps unsent keyboard input in its own queue. See the [server queue implementation](https://github.com/openai/codex/blob/rust-v0.171.0/codex-rs/ext/queue/src/service.rs) and the [terminal input queue](https://github.com/openai/codex/blob/rust-v0.171.0/codex-rs/tui/src/chatwidget/input_flow.rs#L175-L237).

### Delivery restricted to an open terminal

The investigation also tested a stricter requirement. To restrict delivery to an open terminal, Codex would have to check that the intended terminal is still attached when the notice starts a turn. If the terminal closes first, Codex would have to expire only the notice and preserve queued human input. The tested interfaces lack an operation that enforces these conditions together.

An earlier experiment tagged notices with queue metadata. Deleting a tagged notice preserved a queued human prompt. When the notice came first, Codex began processing it before the resume hook could delete it. Monitoring the terminal process has the same timing problem. Codex can dispatch the notice between the terminal's exit and the monitor's deletion request.

Checking for an idle thread before calling `turn/start` also leaves a gap. In an earlier experiment, a human started a turn in that gap. Codex then added the notice to the human turn. See the [turn submission code](https://github.com/openai/codex/blob/rust-v0.171.0/codex-rs/app-server/src/request_processors/turn_processor.rs#L722-L764).

In an earlier run without the managed daemon, the probe bypassed hook trust checks. A mention sent after exit first appeared on manual resume. In a separate shared-server run with hosted GPT-6.2 Sol, the model replied with the exact Zulip link.
