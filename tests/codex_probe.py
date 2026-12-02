import argparse
import contextlib
from dataclasses import dataclass
import fcntl
import hashlib
import http.server
import json
import os
from pathlib import Path
import pty
import queue
import re
import select
import shutil
import shlex
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import uuid

from realm.fixture import CHANNEL, Realm


def wait_for(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.05)
    return None


class Responses(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Content-Encoding") == "zstd":
            from compression import zstd
            raw = zstd.decompress(raw)
        messages = [i for i in json.loads(raw)["input"] if i.get("role") == "user"]
        content = messages[-1]["content"]
        text = content if isinstance(content, str) else content[-1]["text"]
        gate = self.server.holds.get(text)
        if gate:
            started, release = gate
            started.set()
            release.wait()
        reply = "ACK " + text[-200:]
        number = uuid.uuid4().hex
        item = {"type": "message", "role": "assistant", "id": "msg_" + number, "status": "completed",
                "content": [{"type": "output_text", "text": reply}]}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.event("response.created", response={"id": number})
        self.event("response.output_item.added", output_index=0, item=dict(item, content=[], status="in_progress"))
        self.event("response.output_text.delta", output_index=0, content_index=0, item_id=item["id"], delta=reply)
        self.event("response.output_item.done", output_index=0, item=item)
        usage = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
        self.event("response.completed", response={"id": number, "status": "completed", "output": [item],
                                                   "usage": usage})

    def event(self, kind, **fields):
        body = json.dumps({"type": kind, **fields})
        self.wfile.write(f"event: {kind}\ndata: {body}\n\n".encode())
        self.wfile.flush()


class Tui:
    def __init__(self, args, cwd, env, cleanup):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            fcntl.ioctl(1, termios.TIOCSWINSZ, struct.pack("HHHH", 45, 140, 0, 0))
            os.execvpe(args[0], args, env)
        self.recent_output = b""
        self.queue_preview = threading.Event()
        self.expected_preview = None
        self.rendered = threading.Event()
        self.closed = False
        self.exit_code = None
        cleanup.callback(self.kill)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            while data := os.read(self.fd, 65536):
                output = self.recent_output + data
                self.recent_output = output[-3000:]
                if self.expected_preview and self.expected_preview.search(output):
                    self.queue_preview.set()
                if b"for shortcuts" in output:
                    self.rendered.set()
                if b"\x1b[6n" in data:
                    os.write(self.fd, b"\x1b[1;1R")
        except OSError:
            pass

    def last_screen(self):
        text = self.recent_output.decode(errors="replace")
        return re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)[-700:]

    def type_prompt(self, text, submit=b"\r"):
        os.write(self.fd, text.encode())
        time.sleep(0.3)
        os.write(self.fd, submit)

    def queue_keyboard_prompt(self, text):
        self.expected_preview = re.compile(rb"Queued follow-up inputs.{0,160}" +
                                           "↳ ".encode() + rb"(?:\x1b\[[0-9;]*m)*" + re.escape(text.encode()),
                                           re.DOTALL)
        self.type_prompt(text, submit=b"\t")
        if not self.queue_preview.wait(5):
            raise AssertionError("The terminal did not show the prompt in its queue preview")

    def exit_normally(self):
        self.type_prompt("/exit")
        if not wait_for(lambda: self._reap(os.WNOHANG), timeout=10):
            raise TimeoutError(f"The terminal client did not exit. {self.last_screen()}")
        if self.exit_code != 0:
            raise RuntimeError(f"The terminal client exited with status {self.exit_code}")

    def _reap(self, options):
        pid, status = os.waitpid(self.pid, options)
        if pid:
            self.closed = True
            os.close(self.fd)
            self.exit_code = os.waitstatus_to_exitcode(status)
            return True
        return False

    def kill(self):
        if not self.closed:
            try:
                os.kill(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self._reap(0)
        return self.exit_code


@dataclass(frozen=True)
class Item:
    thread: str
    role: str
    text: str
    turn: str


def transcript(home):
    path = home / "thread_history_1.sqlite"
    if not path.exists():
        return []
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='thread_items'").fetchone():
            return []
        rows = db.execute("""SELECT thread_id, item_type, coalesce(json_extract(item_json, '$.text'),
                             json_extract(item_json, '$.content[0].text')), turn_id FROM thread_items
                             WHERE item_type IN ('userMessage','agentMessage') ORDER BY rowid""")
        return [Item(*row) for row in rows]


def shared_request(sock, method, params):
    from websockets.sync.client import unix_connect

    with unix_connect(str(sock), open_timeout=5, close_timeout=1) as client:
        def call(number, name, args):
            client.send(json.dumps({"id": number, "method": name, "params": args}))
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                reply = json.loads(client.recv(timeout=max(0, deadline - time.monotonic())))
                if reply.get("id") == number:
                    if "error" in reply:
                        raise RuntimeError(f"Codex rejected {name}: {reply['error']['code']}")
                    return reply["result"]
            raise TimeoutError(f"Codex did not answer {name}")

        call(1, "initialize", {"clientInfo": {"name": "mention-probe", "version": "1"},
                               "capabilities": {"experimentalApi": True}})
        client.send(json.dumps({"method": "initialized"}))
        return call(2, method, params)


def count_receipts(rows, thread_id, text):
    matches = [(row.thread, row.role) for row in rows
               if (row.role, row.text) in (("userMessage", text), ("agentMessage", "ACK " + text))]
    if any(tid != thread_id for tid, _ in matches):
        raise AssertionError("An input or its acknowledgement appeared in the wrong thread")
    return [sum(role == expected for _, role in matches) for expected in ("userMessage", "agentMessage")]


class Mentions:
    def __init__(self, realm, name, topic, thread_id, env, cleanup):
        self.realm = realm
        self.topic = topic
        self.user = realm.request("users/me", profile=name)
        program = Path(__file__).resolve().parents[1] / "bin" / "zulip-mention-listener"
        digest = hashlib.sha256(f"codex:{thread_id}".encode()).hexdigest()
        profile = Path(env["HOME"]) / ".config/pony-zulip/sessions" / digest / "zuliprc"
        profile.parent.mkdir(parents=True)

        def enroll():
            incoming = profile.with_name("incoming")
            shutil.copyfile(realm.directory / f"{name}.zuliprc", incoming)
            incoming.replace(profile)

        if name == "bravo":
            enroll()
        self.process = cleanup.enter_context(subprocess.Popen(
            [program, "--codex", thread_id],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ))
        self.notices = queue.Queue()
        status = queue.Queue()
        for stream, sink in ((self.process.stdout, self.notices), (self.process.stderr, status)):
            reader = threading.Thread(target=self.collect, args=(stream, sink), daemon=True)
            reader.start()
            cleanup.callback(reader.join, 2)
        cleanup.callback(self.process.kill)
        if name == "alpha":
            enroll()
        if status.get(timeout=12) != "Listening for Zulip mentions.":
            raise RuntimeError("Listener failed to register with Zulip")

    @staticmethod
    def collect(stream, sink):
        for line in stream:
            sink.put(line.rstrip())

    def next(self):
        mention = f"@**{self.user['full_name']}|{self.user['user_id']}**"
        mid = self.realm.request("messages", {"type": "channel", "to": CHANNEL,
                                              "topic": self.topic, "content": mention})["id"]
        expected = f"Zulip mention: https://{self.realm.host}/#narrow/id/{mid}"
        deadline = time.monotonic() + 12
        while self.notices.get(timeout=max(0, deadline - time.monotonic())) != expected:
            pass
        return expected


def trust_fixture_hook(home, work, env, command):
    with subprocess.Popen(["codex", "app-server", "--stdio"], cwd=work, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0) as server:
        def call(number, method, params):
            server.stdin.write((json.dumps({"id": number, "method": method, "params": params}) + "\n").encode())
            deadline = time.monotonic() + 10
            while select.select([server.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                response = json.loads(server.stdout.readline())
                if response.get("id") == number:
                    return response["result"]
            raise TimeoutError(f"App server did not answer {method}")
        try:
            call(1, "initialize", {"clientInfo": {"name": "mention-probe", "version": "1"},
                                   "capabilities": {"experimentalApi": True}})
            result = call(2, "hooks/list", {"cwds": [str(work)]})
        finally:
            server.kill()
    hook, = result["data"][0]["hooks"]
    if hook["command"] != command or Path(hook["sourcePath"]) != home / "hooks.json":
        raise RuntimeError("Unexpected hook in disposable Codex configuration")
    with (home / "config.toml").open("a") as config:
        print(f"\n[hooks.state.{json.dumps(hook['key'])}]", file=config)
        print(f"trusted_hash = {json.dumps(hook['currentHash'])}", file=config)


def shared_exit_probe(sock, home, work, env, args, cleanup, model, terminals, threads, enqueue):
    releases = []
    pending = {}
    human = "keyboard-queued-" + uuid.uuid4().hex
    for name in threads:
        prompt = "hold-before-close-" + name
        started, release = threading.Event(), threading.Event()
        model.holds[prompt] = started, release
        releases.append(release)
        cleanup.callback(release.set)
        terminals[name].type_prompt(prompt)
        if not started.wait(10):
            raise TimeoutError(f"The {name} turn did not start")
        pending[name] = enqueue(name)
    terminals["alpha"].queue_keyboard_prompt(human)
    durable = "operator-queued-" + uuid.uuid4().hex
    subprocess.run(["codex", "queue", "--remote", "unix://" + str(sock), "--thread", threads["alpha"],
                    "--message", durable], env=env, cwd=work, timeout=15, capture_output=True, check=True)

    def queue_texts(name):
        result = shared_request(sock, "thread/queue/list", {"threadId": threads[name]})
        return [part.get("text") for entry in result["data"] for part in entry["input"]]

    for name in ("bravo", "alpha"):
        expected = [pending[name]]
        if name == "alpha":
            expected.append(durable)
        if not wait_for(lambda: set(expected).issubset(queue_texts(name))):
            raise AssertionError(f"{name} queue before close: {queue_texts(name)}; expected {expected}")
        if name == "alpha":
            print(f"shared: Tab prompt visible in terminal queue preview; present in server queue: {human in queue_texts(name)}",
                  flush=True)
        rows = transcript(home)
        for text in expected + ([human] if name == "alpha" else []):
            if count_receipts(rows, threads[name], text) != [0, 0]:
                raise AssertionError("A queued input entered the active turn before the terminal closed")
        if name == "bravo":
            terminals[name].exit_normally()
        elif terminals[name].kill() != -signal.SIGKILL:
            raise AssertionError("The alpha terminal did not exit on SIGKILL")
        print(f"shared: {name} closed with status {terminals[name].exit_code}; confirmed pending {expected}",
              flush=True)

    detached = {name: enqueue(name) for name in threads}
    for release in releases:
        release.set()

    def inventory(rows):
        counts = {name: {"pending": count_receipts(rows, tid, pending[name]),
                         "sent_after_close": count_receipts(rows, tid, detached[name])}
                  for name, tid in threads.items()}
        for kind, text in (("keyboard_human", human), ("operator_human", durable)):
            counts["alpha"][kind] = count_receipts(rows, threads["alpha"], text)
        return counts

    wait_for(lambda: all(values["sent_after_close"] == [1, 1] for values in inventory(transcript(home)).values()),
             timeout=12)
    before = inventory(transcript(home))
    print("shared: before resume [user messages, acknowledgements] " + json.dumps(before), flush=True)

    for name, tid in threads.items():
        hook = home / "session-start.json"
        hook.unlink(missing_ok=True)
        terminal = Tui([*args, "resume", tid], work, env, cleanup)
        if not terminal.rendered.wait(12):
            raise TimeoutError(f"Resumed {name} terminal did not render")
        marker = "resumed-" + name
        terminal.type_prompt(marker)
        if not wait_for(lambda: count_receipts(transcript(home), tid, marker) == [1, 1]):
            raise AssertionError(f"The resumed {name} terminal did not reach its original thread")
        print(f"shared: {name} reattached; SessionStart hook ran: {hook.exists()}", flush=True)

    fresh = {name: enqueue(name) for name in threads}
    def fresh_transcript():
        rows = transcript(home)
        if all(count_receipts(rows, threads[name], notice) == [1, 1] for name, notice in fresh.items()):
            return rows

    rows = wait_for(fresh_transcript)
    if not rows:
        raise AssertionError("Expected one fresh mention and one acknowledgement in each resumed thread")
    print("shared: after fresh acknowledgements [user messages, acknowledgements] " + json.dumps(inventory(rows)),
          flush=True)
    print("shared: both fresh mentions acknowledged once in their own threads",
          flush=True)


def model_fixture(cleanup):
    temp = Path(cleanup.enter_context(tempfile.TemporaryDirectory()))
    work = temp / "checkout"
    home = temp / "config"
    for folder in (work, home, temp / "user", temp / "run"):
        folder.mkdir(mode=0o700)
    model = cleanup.enter_context(http.server.ThreadingHTTPServer(("127.0.0.1", 0), Responses))
    model.holds = {}
    threading.Thread(target=model.serve_forever, daemon=True).start()
    cleanup.callback(model.shutdown)
    env = {"PATH": os.environ["PATH"], "HOME": str(temp / "user"), "CODEX_HOME": str(home),
           "XDG_RUNTIME_DIR": str(temp / "run"), "LANG": "C.UTF-8", "TERM": "xterm-256color",
           "GIT_ALLOW_PROTOCOL": "file", "OPENAI_API_KEY": "dummy-loopback-model-key"}
    (home / "config.toml").write_text(f'''model = "gpt-5.4"
model_provider = "fixture"
check_for_update_on_startup = false
approval_policy = "never"
sandbox_mode = "read-only"
[features]
plugins = false
[projects.{json.dumps(str(work))}]
trust_level = "trusted"
[analytics]
enabled = false
[model_providers.fixture]
name = "local fixture"
base_url = "http://127.0.0.1:{model.server_port}/v1"
wire_api = "responses"
supports_websockets = false
requires_openai_auth = false
''')
    return temp, work, home, model, env


def diagnose(directory, shared):
    realm = Realm(directory)
    kind = "shared" if shared else "stock"
    topic = "codex-" + uuid.uuid4().hex
    with contextlib.ExitStack() as cleanup:
        temp, work, home, model, env = model_fixture(cleanup)
        hook_record = home / "session-start.json"
        hook = {"type": "command", "command": "cat > " + shlex.quote(str(hook_record))}
        (home / "hooks.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [hook]}]}}))

        trust_fixture_hook(home, work, env, hook["command"])

        def hook_id(source):
            record = json.loads(hook_record.read_text())
            if (record["hook_event_name"], record["source"], record["cwd"]) != ("SessionStart", source, str(work)):
                raise AssertionError(f"SessionStart hook did not identify the {source} session")
            return record["session_id"]

        remote = []
        if shared:
            sock = temp / "app.sock"
            endpoint = "unix://" + str(sock)
            app = cleanup.enter_context(subprocess.Popen(
                ["codex", "app-server", "--listen", endpoint], env=env, cwd=work,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))
            cleanup.callback(app.kill)
            if not wait_for(sock.exists):
                raise RuntimeError("Private app server did not open its socket")
            remote = ["--remote", endpoint]
        args = ["codex", *remote, "--no-alt-screen"]
        threads = {}
        terminals = {}
        feeds = {}

        def start(name):
            hook_record.unlink(missing_ok=True)
            marker = topic + "-" + name
            terminals[name] = Tui([*args, marker], work, env, cleanup)
            tid = wait_for(lambda: next((row.thread for row in transcript(home)
                                        if row.role == "agentMessage" and row.text == "ACK " + marker), None), timeout=30)
            if not tid:
                raise RuntimeError(f"Missing {name} startup acknowledgement. {terminals[name].last_screen()}")
            threads[name] = hook_id("startup")
            if threads[name] != tid:
                raise AssertionError(f"{name} hook UUID differs from the startup transcript")
            feeds[name] = Mentions(realm, name, topic, threads[name], env, cleanup)

        def enqueue(name):
            notice = feeds[name].next()
            subprocess.run(["codex", "queue", *remote, "--thread", threads[name], "--message", notice],
                           env=env, cwd=work, timeout=15, capture_output=True, check=True)
            print(f"{kind}: queued {notice} for {name} thread {threads[name]}", flush=True)
            return notice

        def acknowledged(name, text):
            return any(row.thread == threads[name] and row.role == "agentMessage" and row.text == "ACK " + text
                       for row in transcript(home))

        start("alpha")
        idle_notice = enqueue("alpha")
        live = bool(wait_for(lambda: acknowledged("alpha", idle_notice), 5))
        print(f"{kind}: idle notice acknowledged within five seconds: {live}", flush=True)
        if shared:
            start("bravo")
            for busy, idle in (("alpha", "bravo"), ("bravo", "alpha")):
                def idle_status():
                    state = shared_request(sock, "thread/read", {"threadId": threads[busy]})["thread"]["status"]
                    return state["type"] == "idle"

                if not wait_for(idle_status):
                    raise TimeoutError(f"{busy} did not reach idle before the human turn")
                prompt = "hold-" + uuid.uuid4().hex
                started, release = threading.Event(), threading.Event()
                model.holds[prompt] = started, release
                cleanup.callback(release.set)
                terminals[busy].type_prompt(prompt)
                if not started.wait(10):
                    raise TimeoutError(f"{busy}'s model request did not start")
                queued = enqueue(busy)
                immediate = enqueue(idle)
                if not wait_for(lambda: acknowledged(idle, immediate)):
                    raise TimeoutError(f"{idle} missed the mention while {busy} was held")
                if acknowledged(busy, queued):
                    raise AssertionError(f"A mention interrupted {busy}'s turn")
                release.set()
                if not wait_for(lambda: acknowledged(busy, queued)):
                    raise TimeoutError(f"{busy} missed its notice after the held turn")
                rows = transcript(home)
                held_reply, = [row for row in rows if row.thread == threads[busy] and
                               row.role == "agentMessage" and row.text == "ACK " + prompt]
                delivered, = [row for row in rows if row.thread == threads[busy] and
                              row.role == "userMessage" and row.text == queued]
                if rows.index(delivered) <= rows.index(held_reply) or delivered.turn == held_reply.turn:
                    raise AssertionError("The queued notice did not start a separate turn after the human reply")
                for owner, notice in ((busy, queued), (idle, immediate)):
                    if count_receipts(rows, threads[owner], notice) != [1, 1]:
                        raise AssertionError("Expected one mention and one acknowledgement")
                print(f"shared: {busy} idle check -> human turn {held_reply.turn} -> notice turn {delivered.turn}",
                      flush=True)
            print("shared: both session transcripts passed idle/busy isolation and ordering", flush=True)

            shared_exit_probe(sock, home, work, env, args, cleanup, model, terminals, threads, enqueue)
            return

        if terminals["alpha"].kill() != -signal.SIGKILL:
            raise AssertionError("The stock terminal did not exit on SIGKILL")
        closed = enqueue("alpha")
        after_close = bool(wait_for(lambda: acknowledged("alpha", closed), 5))
        hook_record.unlink(missing_ok=True)
        resumed = Tui([*args, "resume", threads["alpha"]], work, env, cleanup)
        if not resumed.rendered.wait(10):
            raise RuntimeError("Resumed Codex TUI did not render its prompt")
        after_resume = bool(wait_for(lambda: acknowledged("alpha", closed), 8))
        checkpoint = "resumed-" + uuid.uuid4().hex
        resumed.type_prompt(checkpoint)
        if not wait_for(lambda: acknowledged("alpha", checkpoint)):
            raise RuntimeError(f"Resumed thread missed its fresh prompt. {resumed.last_screen()}")
        if hook_id("resume") != threads["alpha"]:
            raise AssertionError("Resumed hook UUID differs from the thread that acknowledged the fresh prompt")
        print(f"{kind}: startup and resume hook UUIDs match the session transcripts", flush=True)
        print(f"{kind}: notice sent after SIGKILL acknowledged before resume: {after_close}", flush=True)
        print(f"{kind}: closed-session notice present by manual resume: {after_resume}", flush=True)
        if not after_close and after_resume:
            print(f"{kind}: stale notice first acknowledged on manual resume", flush=True)


def enter_namespace(parser, realm, *, extra_tools=()):
    if os.environ.get("CODEX_MENTION_PROBE_NAMESPACE") != "1":
        for program in ("bwrap", "codex"):
            if not shutil.which(program):
                parser.error(f"{program} must be on PATH")
        repo = Path(__file__).resolve().parents[1]
        executable = Path(shutil.which("codex")).resolve()
        package = executable.parent.parent if executable.parent.name == "bin" else executable.parent
        package_bin = str(Path("/mnt/package") / executable.parent.relative_to(package))
        interpreter = Path(sys.executable).resolve()
        python_mounts = []
        base = Path(sys.base_prefix).resolve()
        hidden = ("/home", "/root", "/mnt", "/run", "/tmp")
        for path in sorted({interpreter, base / "lib", base / sys.platlibdir}):
            if path.exists() and any(path.is_relative_to(root) for root in hidden):
                python_mounts.extend(["--ro-bind", str(path), str(path)])
        import websockets
        websocket_package = str(Path(websockets.__file__).resolve().parent)
        mounts = []
        for name in extra_tools:
            path = shutil.which(name)
            if path is None:
                parser.error(f"{name} must be on PATH")
            mounts.extend(["--ro-bind", str(Path(path).resolve()), f"/mnt/tools/{name}"])
        command = ["bwrap", "--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/",
                   "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/run",
                   "--tmpfs", "/home", "--tmpfs", "/root", "--tmpfs", "/mnt", *python_mounts,
                   "--ro-bind", str(repo), "/mnt/repo",
                   "--ro-bind", websocket_package, "/mnt/pylib/websockets", *mounts,
                   "--ro-bind", str(package), "/mnt/package",
                   "--ro-bind", str(realm), str(realm), "--chdir", "/mnt/repo", "--clearenv",
                   "--setenv", "PYTHONPATH", "/mnt/pylib",
                   "--setenv", "PATH", f"{package_bin}:/mnt/tools:/usr/bin:/bin", "--setenv", "CODEX_MENTION_PROBE_NAMESPACE", "1",
                   "--", str(interpreter), f"tests/{Path(sys.argv[0]).name}", str(realm)]
        os.execvp(command[0], command)


def main():
    parser = argparse.ArgumentParser(description="Probe Codex queue delivery using disposable sessions.")
    parser.add_argument("realm_directory", type=Path)
    args = parser.parse_args()
    realm = args.realm_directory.resolve()
    enter_namespace(parser, realm)
    os.umask(0o077)
    print(subprocess.check_output(["codex", "--version"], text=True).strip(), flush=True)
    for shared in (False, True):
        diagnose(realm, shared)


if __name__ == "__main__":
    main()
