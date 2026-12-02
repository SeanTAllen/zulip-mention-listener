import argparse
import contextlib
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
import uuid

from claude_acceptance import process_running
from codex_probe import (Responses, Tui, count_receipts, enter_namespace, model_fixture, shared_request,
                         transcript, wait_for)
from realm.fixture import CHANNEL, Realm


LAUNCHER = Path(__file__).resolve().parents[1] / "bin/zulip-codex"


class LauncherResponses(Responses):
    def do_POST(self):
        try:
            super().do_POST()
        except (BrokenPipeError, ConnectionResetError):
            pass


def processes():
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = os.fsdecode(path.read_bytes()).rstrip("\0").split("\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        yield int(path.parent.name), args


def listeners():
    return {pid: str(uuid.UUID(args[args.index("--codex") + 1])) for pid, args in processes()
            if Path(args[0]).name == "zulip-mention-listener" and "--codex" in args}


@dataclass
class Attachment:
    terminal: Tui
    listener: int
    thread: str
    server: int
    socket: Path

    def remaining_resources(self):
        remaining = []
        for name, pid in (("listener", self.listener), ("app server", self.server)):
            if process_running(pid):
                remaining.append(f"{name} PID {pid}")
        if self.socket.parent.exists():
            remaining.append(str(self.socket.parent))
        return remaining

    def queued(self, text):
        result = shared_request(self.socket, "thread/queue/list", {"threadId": self.thread})
        return any(part.get("text") == text for entry in result["data"] for part in entry["input"])


def launch(work, env, cleanup, resume=None):
    previous = listeners()
    args = [str(LAUNCHER)]
    if resume:
        args.extend(["resume", resume])
    terminal = Tui(args, work, env, cleanup)
    started = wait_for(lambda: listeners().items() - previous.items(), timeout=30)
    if not started:
        raise TimeoutError(f"The launcher did not start a listener. {terminal.last_screen()}")
    (pid, thread), = started
    if resume and resume != thread:
        raise AssertionError(f"Resumed {resume} but attached listener to {thread}")
    if not terminal.rendered.wait(12):
        raise TimeoutError(f"Codex did not render. {terminal.last_screen()}")
    tui_args = os.fsdecode(Path(f"/proc/{terminal.pid}/cmdline").read_bytes()).split("\0")
    endpoint = tui_args[tui_args.index("--remote") + 1]
    socket = Path(endpoint.removeprefix("unix://"))
    if not endpoint.startswith("unix://") or not socket.is_socket():
        raise AssertionError(f"The terminal did not attach to a Unix socket: {endpoint}")
    servers = [pid for pid, args in processes() if args[1:] == ["app-server", "--listen", endpoint]]
    if len(servers) != 1:
        raise AssertionError(f"Expected one app server listening on {endpoint}, found {servers}")
    return Attachment(terminal, pid, thread, servers[0], socket)


def verify_notices(rows, threads, expected):
    for name, notices in expected.items():
        thread = threads[name]
        for text, allowed in notices.items():
            link = re.compile(re.escape(text.removeprefix("Zulip mention: ")) + r"(?!\d)")
            for row in rows:
                if link.search(row.text or "") and (
                        row.thread != thread or row.text not in (text, "ACK " + text)):
                    raise AssertionError(f"{name}'s mention appeared in an unexpected message: {text}")
            counts = count_receipts(rows, thread, text)
            if counts[0] != counts[1] or counts[0] not in allowed:
                raise AssertionError(f"{name} received {counts} for {text}, expected {allowed} copies")


def acceptance(realm, cleanup):
    _, work, home, model, env = model_fixture(cleanup)
    model.RequestHandlerClass = LauncherResponses
    topic = "launcher-" + uuid.uuid4().hex
    bots = {name: realm.request("users/me", profile=name) for name in ("alpha", "bravo")}
    sessions = {name: launch(work, env, cleanup) for name in bots}
    threads = {name: session.thread for name, session in sessions.items()}
    if len(set(threads.values())) != len(threads):
        raise AssertionError("Two terminals in one checkout received the same thread ID")
    if any(row.role == "agentMessage" for row in transcript(home)):
        raise AssertionError("Starting an empty terminal caused a model reply")

    expected = {name: {} for name in bots}

    def send(name, copies=(1,)):
        bot = bots[name]
        content = f"@**{bot['full_name']}|{bot['user_id']}** {topic}"
        mid = realm.request("messages", {"type": "channel", "to": CHANNEL,
                                         "topic": topic, "content": content})["id"]
        text = f"Zulip mention: https://{realm.host}/#narrow/id/{mid}"
        expected[name][text] = copies
        return text

    def received(name, text):
        return count_receipts(transcript(home), threads[name], text) == [1, 1]

    def ready(name):
        for _ in range(6):
            notice = send(name, copies=(0, 1))
            if wait_for(lambda: received(name, notice), timeout=3):
                expected[name][notice] = (1,)
                return
        raise TimeoutError(f"No idle mention reached {name}. {sessions[name].terminal.last_screen()}")

    for name, thread in threads.items():
        digest = hashlib.sha256(f"codex:{thread}".encode()).hexdigest()
        folder = Path(env["HOME"]) / ".config/pony-zulip/sessions" / digest
        folder.mkdir(parents=True, exist_ok=True)
        incoming = folder / "incoming"
        shutil.copyfile(realm.directory / f"{name}.zuliprc", incoming)
        incoming.replace(folder / "zuliprc")
        ready(name)

    def hold_turn(name, prompt):
        started, release = threading.Event(), threading.Event()
        model.holds[prompt] = started, release
        cleanup.callback(release.set)
        sessions[name].terminal.type_prompt(prompt)
        if not started.wait(12):
            raise TimeoutError(f"The model did not receive the prompt typed in {name}")
        return release

    for busy, idle in (("alpha", "bravo"), ("bravo", "alpha")):
        hold = f"{topic}-{busy}"
        release = hold_turn(busy, hold)
        queued = send(busy)
        immediate = send(idle)
        if not wait_for(lambda: sessions[busy].queued(queued)):
            raise TimeoutError(f"Codex did not queue {busy}'s mention during the held turn")
        if not wait_for(lambda: received(idle, immediate)):
            raise TimeoutError(f"{idle} did not acknowledge its mention while {busy} was held")
        if count_receipts(transcript(home), threads[busy], queued) != [0, 0]:
            raise AssertionError("A queued mention entered the transcript during a held turn")
        release.set()
        if not wait_for(lambda: received(busy, queued)):
            raise TimeoutError(f"{busy} did not acknowledge its queued mention")
        rows = transcript(home)
        if count_receipts(rows, threads[busy], hold) != [1, 1]:
            raise AssertionError(f"The prompt typed in {busy}'s terminal reached the wrong thread")
        held_reply, = [row for row in rows if row.role == "agentMessage" and row.text == "ACK " + hold]
        notice, = [row for row in rows if row.role == "userMessage" and row.text == queued]
        if rows.index(notice) <= rows.index(held_reply) or notice.turn == held_reply.turn:
            raise AssertionError("The queued mention did not start a separate turn after the human reply")
        print(f"{busy} queued and {idle} idle mentions each reached their own thread", flush=True)

    for name, session in sessions.items():
        release = None
        if name == "alpha":
            session.terminal.exit_normally()
        else:
            release = hold_turn(name, f"{topic}-kill-during-turn")
            if session.terminal.kill() != -signal.SIGKILL:
                raise AssertionError("The launch PID did not exit on SIGKILL")
        send(name, copies=(0,))
        if not wait_for(lambda: not session.remaining_resources(), timeout=10):
            raise AssertionError(f"Resources survived {name}'s exit: {session.remaining_resources()}")
        if release is not None:
            release.set()
        send(name, copies=(0,))

    for name, thread in threads.items():
        sessions[name] = launch(work, env, cleanup, resume=thread)
        marker = f"resumed-{topic}-{name}"
        sessions[name].terminal.type_prompt(marker)
        if not wait_for(lambda: received(name, marker)):
            raise AssertionError(f"The resumed {name} terminal did not reach its original thread")
        ready(name)

    verify_notices(transcript(home), threads, expected)
    for name, thread in threads.items():
        print(f"{name} resumed {thread} and acknowledged a fresh mention. "
              "Neither detached mention appeared.", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Test the launcher with stock Codex and a disposable Zulip realm.")
    parser.add_argument("realm_directory", type=Path)
    args = parser.parse_args()
    directory = args.realm_directory.resolve()
    enter_namespace(parser, directory, extra_tools=("websocat",))
    os.umask(0o077)
    print(subprocess.check_output(["codex", "--version"], text=True).strip(), flush=True)
    with contextlib.ExitStack() as cleanup:
        acceptance(Realm(directory), cleanup)


if __name__ == "__main__":
    main()
