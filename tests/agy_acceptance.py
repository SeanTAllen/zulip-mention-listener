import argparse
import contextlib
import http.server
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import tempfile
import threading
import uuid

from claude_acceptance import process_running, wait_for
from codex_probe import Tui
from realm.fixture import CHANNEL, Realm


WORKER = Path(__file__).resolve().parents[1] / "bin/zulip-agy"
NOTICE = re.compile(r"Zulip mention: https://localhost\.localdomain:\d+/#narrow/id/\d+")
BOTS = {"alpha": "Fixture A", "bravo": "Fixture B"}


class Gemini(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        incoming = []
        for message in reversed(request["contents"]):
            if message["role"] != "user":
                break
            incoming.extend(part.get("text", "") for part in message["parts"])
        text = "\n".join(incoming)
        start = re.search(r"<USER_REQUEST>\s*Start (Fixture [AB])\s*</USER_REQUEST>", text)
        if start:
            command = shlex.join([str(WORKER), start[1]])
            reply = {"functionCall": {"name": "run_command", "args": {"CommandLine": command,
                    "toolSummary": "Listen for Zulip mentions", "WaitMsBeforeAsync": 500, "IsDaemon": True}}}
        elif "<USER_REQUEST>\nHOLD" in text:
            self.server.busy.set()
            if not self.server.release.wait(45):
                self.send_error(504)
                return
            reply = {"functionCall": {"name": "read_file", "args": {"Path": str(self.server.test_file)}}}
        elif result := next((part["functionResponse"] for part in request["contents"][-1]["parts"]
                             if part.get("functionResponse", {}).get("name") == "read_file"), None):
            output = result["response"].get("output", "")
            if "fixture read marker" in output:
                self.server.during_read.extend(NOTICE.findall(output))
            reply = {"text": "ACK " + " ".join(NOTICE.findall(output))}
        elif "<SYSTEM_MESSAGE>" in text and NOTICE.search(text):
            reply = {"text": "ACK " + " ".join(NOTICE.findall(text))}
        else:
            reply = {"text": "Ready"}
        candidate = {"content": {"role": "model", "parts": [reply]}, "finishReason": "STOP", "index": 0}
        body = ("data: " + json.dumps({"candidates": [candidate]}) + "\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def listener_pid(profile):
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = path.read_bytes().rstrip(b"\0").split(b"\0")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if len(args) >= 3 and args[0].endswith(b"/zulip-mention-listener") and args[-2:] == [
                b"--profile", os.fsencode(profile)]:
            return int(path.parent.name)


class Session:
    def __init__(self, name, env, work, cleanup, resume=None):
        args = ["agy"]
        if resume:
            args.extend(["--conversation", resume])
        self.home = Path(env["HOME"])
        brain = self.home / ".gemini/antigravity-cli/brain"
        old_logs = set((brain / resume / ".system_generated/tasks").glob("*.log")) if resume else set()
        self.terminal = Tui(args, work, env, cleanup)
        if not self.terminal.rendered.wait(15):
            raise TimeoutError(f"Antigravity did not open its prompt. {self.terminal.last_screen()}")
        self.terminal.type_prompt(f"Start {BOTS[name]}")
        wait_for("approval prompt", lambda: "Run this command?" in self.terminal.last_screen())
        self.terminal.type_prompt("")
        enrollment = self.home / f"{name}.ids"
        count = 2 if resume else 1
        self.id = wait_for("enrollment identity", lambda: enrollment.exists() and
                           len(ids := enrollment.read_text().splitlines()) == count and ids[-1])
        if resume and self.id != resume:
            raise AssertionError("Resuming Antigravity changed the enrollment identity")
        self.data = brain / self.id / ".system_generated"
        self.listener = wait_for("enrolled listener", lambda: listener_pid(self.home / self.id / "zuliprc"))
        wait_for("listener to register with Zulip", lambda: any(
            "Listening for Zulip mentions." in path.read_text() for path in set((self.data / "tasks").glob("*.log")) - old_logs))

    def seen(self, kind, notice):
        path = self.data / "logs/transcript.jsonl"
        if not path.exists():
            return 0
        with path.open() as records:
            rows = [json.loads(line) for line in records if line.endswith("\n")]
        return sum(NOTICE.findall(row.get("content", "") or "").count(notice) for row in rows
                   if row["type"] == kind and row["status"] == "DONE")

    def queued(self, notice):
        for path in (self.data / "messages").glob("*.json"):
            if path.name == "read.json":
                continue
            try:
                message = json.loads(path.read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                continue
            if message.get("recipient") == self.id and message.get("content") == notice:
                return True
        return False

    def ack(self, notice):
        wait_for(f"{self.id} to acknowledge {notice}", lambda: self.seen("PLANNER_RESPONSE", notice))

    def stop(self, abrupt=False):
        if abrupt:
            if self.terminal.kill() != -signal.SIGKILL:
                raise AssertionError("The fixture did not kill the Antigravity process")
        else:
            self.terminal.exit_normally()
        wait_for("listener to stop", lambda: not process_running(self.listener), timeout=8)


def acceptance(realm, temp, cleanup):
    work = temp / "checkout"
    home = temp / "home"
    work.mkdir()
    cfg = home / ".gemini/antigravity-cli"
    (cfg / "cache").mkdir(parents=True)
    (cfg / "cache/onboarding.json").write_text(json.dumps({
        "onboardingComplete": True, "consumerOnboardingComplete": True}))
    (cfg / "settings.json").write_text(json.dumps({
        "modelProvider": "gemini", "trustedWorkspaces": [str(work)]}))
    (home / "bin").mkdir()
    stub = home / "bin/zulip-enroll"
    stub.write_text("""#!/usr/bin/env bash
set -eu
[[ $# == 4 && $1 == --session && $2 == "antigravity:$ANTIGRAVITY_CONVERSATION_ID" && $3 == -- ]]
case $4 in
  'Fixture A') name=alpha ;;
  'Fixture B') name=bravo ;;
  *) exit 1 ;;
esac
dir="$HOME/$ANTIGRAVITY_CONVERSATION_ID"
mkdir -p -- "$dir"
cp -- "$HOME/$name.zuliprc" "$dir/zuliprc"
printf '%s\\n' "$ANTIGRAVITY_CONVERSATION_ID" >> "$HOME/$name.ids"
printf '%s\\n' "$dir/zuliprc"
""")
    stub.chmod(0o700)
    bots = {name: realm.request("users/me", profile=name) for name in BOTS}
    for name in BOTS:
        shutil.copyfile(realm.directory / f"{name}.zuliprc", home / f"{name}.zuliprc")
    server = cleanup.enter_context(http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gemini))
    server.busy = threading.Event()
    server.release = threading.Event()
    server.test_file = work / "marker.txt"
    server.test_file.write_text("fixture read marker\n")
    server.during_read = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cleanup.callback(server.shutdown)
    cleanup.callback(server.release.set)
    env = {"PATH": str(home / "bin") + os.pathsep + os.environ["PATH"], "HOME": str(home),
           "TERM": "xterm-256color", "SHELL": "/bin/bash", "LANG": "C.UTF-8",
           "GEMINI_API_KEY": "local-fixture", "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}"}
    topic = "agy-" + uuid.uuid4().hex
    expected = {name: {} for name in BOTS}

    def send(name, copies=1):
        user = bots[name]
        content = f"@**{user['full_name']}|{user['user_id']}** {topic}"
        mid = realm.request("messages", {"type": "channel", "to": CHANNEL,
                                         "topic": topic, "content": content})["id"]
        notice = f"Zulip mention: https://{realm.host}/#narrow/id/{mid}"
        expected[name][notice] = copies
        return notice

    send("alpha", 0)
    sessions = {name: Session(name, env, work, cleanup) for name in BOTS}
    if sessions["alpha"].id == sessions["bravo"].id:
        raise AssertionError("Two active terminals enrolled the same conversation")
    for name, session in sessions.items():
        session.ack(send(name))

    alpha, bravo = sessions.values()
    alpha.terminal.type_prompt("HOLD")
    wait_for("held model request", server.busy.is_set)
    pending = send("alpha")
    wait_for("message in busy conversation's inbox", lambda: alpha.queued(pending))
    bravo.ack(send("bravo"))
    if alpha.seen("PLANNER_RESPONSE", pending):
        raise AssertionError("The held conversation already acknowledged its mention")
    server.release.set()
    alpha.ack(pending)
    if server.during_read != [pending]:
        raise AssertionError("Antigravity did not deliver the busy mention with the next tool result")

    alpha.stop()
    bravo.stop(abrupt=True)
    for name in BOTS:
        send(name, 0)
    for name, previous in list(sessions.items()):
        session = sessions[name] = Session(name, env, work, cleanup, previous.id)
        session.ack(send(name))
        session.stop()

    for name, session in sessions.items():
        for owner, notices in expected.items():
            for notice, copies in notices.items():
                expected_count = copies if owner == name else 0
                for kind in ("SYSTEM_MESSAGE", "PLANNER_RESPONSE"):
                    count = session.seen(kind, notice)
                    if count != expected_count:
                        raise AssertionError(f"{name}: {count} {kind} for {notice}, expected {expected_count}")
    print("Passed Antigravity CLI session isolation, busy and idle delivery, exit, SIGKILL and resume")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("realm_directory", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="agy-zulip-") as folder, contextlib.ExitStack() as cleanup:
        acceptance(Realm(args.realm_directory), Path(folder), cleanup)
