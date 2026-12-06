import json
import os
from pathlib import Path
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from process_status import process_running
from scripted_zulip import EXECUTABLE


BIN = EXECUTABLE.parent
THREAD = "961c0d9e-eec8-4658-93fc-b776f0b17e2a"
OTHER = "8b6bab82-ffa5-4006-88f4-ebf3c8671daa"


def fake_program():
    signal.alarm(90)
    program = Path(sys.argv[0]).name
    args = sys.argv[1:]

    def record(name, value):
        path = Path(name)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value))
        temporary.rename(path)

    def record_process(name):
        mask = os.umask(0)
        os.umask(mask)
        record(name, {"args": args, "pid": os.getpid(), "group": os.getpgrp(), "umask": mask})

    if any("realm.example" in arg for arg in args):
        record("notice-in-argv", program)
    if program == "jq":
        os.execv(Path(sys.argv[0]).with_name("real-jq"), sys.argv)
    elif program == "websocat":
        record_process("observer")
        request = json.loads(input())
        assert request["method"] == "initialize"
        path = args[-1].removeprefix("ws-c:unix:")
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(path)
            record("handshake", request["id"])
            if Path("reject").exists():
                print(json.dumps({"id": request["id"], "error": {"code": -1}}), flush=True)
                return
            print(json.dumps({"id": request["id"], "result": {}}), flush=True)
            assert json.loads(input())["method"] == "initialized"
            while not Path("tui").exists():
                time.sleep(0.01)
            for event in json.loads(Path("events").read_text()):
                print(json.dumps(event), flush=True)
            if Path("close-observer").exists():
                return
            for index, line in enumerate(sys.stdin, start=1):
                request = json.loads(line)
                record(f"request-{index}", request)
                if Path("block-queue").exists():
                    continue
                response = {"result": {}}
                if Path("reject-queue").exists():
                    response = {"error": {"code": -1, "message": "queue unavailable"}}
                print(json.dumps({"id": 999, "result": {}}), flush=True)
                print(json.dumps({"id": request["id"], **response}), flush=True)
            record("requests-ended", True)
    elif program == "zulip-mention-listener":
        record_process("listener")
        for line in json.loads(Path("lines").read_text()):
            print(line, flush=True)
        if Path("end-listener").exists():
            sys.exit(1)
        signal.pause()
    elif args[0] == "app-server":
        if Path("spawn-grandchild").exists() and os.fork() == 0:
            signal.alarm(90)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            record_process("grandchild")
            signal.pause()
            os._exit(0)
        if Path("resist-term").exists():
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(args[args.index("--listen") + 1].removeprefix("unix://"))
            server.listen()
            record_process("server")
            while True:
                signal.pause()
    elif args[0] == "queue":
        record("queue-cli", args)
        sys.exit(1)
    else:
        assert Path("handshake").exists()
        record_process("tui")
        while not Path("exit-tui").exists():
            time.sleep(0.01)
        sys.exit(23)


def started(thread=THREAD, ephemeral=False, source="user"):
    return {"method": "thread/started", "params": {"thread": {
        "id": thread, "ephemeral": ephemeral, "threadSource": source,
    }}}


def status(thread, state):
    return {"method": "thread/status/changed",
            "params": {"threadId": thread, "status": {"type": state}}}


class CodexLauncher(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        directory = self.work / "bin"
        directory.mkdir()
        self.launcher = directory / "zulip-codex"
        for name in ("zulip-codex", "zulip-codex-worker"):
            shutil.copy2(BIN / name, directory)
        if sys.platform == "darwin":
            shutil.copy2(BIN / "zulip-darwin.py", directory)
        (directory / "real-jq").symlink_to(shutil.which("jq"))
        for name in ("codex", "zulip-mention-listener", "websocat", "jq"):
            fake = directory / name
            fake.write_text(
                f"#!{sys.executable}\nimport sys\n"
                f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n"
                "from test_codex_launcher import fake_program\nfake_program()\n"
            )
            fake.chmod(0o700)
        self.env = {**os.environ, "PATH": str(directory) + os.pathsep + os.environ["PATH"],
                    "HOME": work.name}

    def record(self, name):
        return json.loads((self.work / name).read_text())

    def wait_for(self, check, description, timeout=6):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(0.02)
        self.fail(f"Timed out waiting for {description}. {self.stderr()}")

    def stderr(self):
        return (self.work / "stderr").read_text()

    def await_file(self, name):
        self.wait_for(lambda: (self.work / name).exists(), name)
        return self.record(name)

    def launch(self, args=(), events=(), lines=(), flags=()):
        for flag in flags:
            (self.work / flag).touch()
        (self.work / "events").write_text(json.dumps(events))
        (self.work / "lines").write_text(json.dumps(lines))
        with (self.work / "stderr").open("w") as err:
            self.child = subprocess.Popen(
                [self.launcher, *args], cwd=self.work, env=self.env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                start_new_session=True, umask=0o027,
            )
        self.addCleanup(self.stop_children)

    def stop_children(self):
        self.child.kill()
        self.child.wait(timeout=5)
        server = self.work / "server"
        if server.exists():
            group = self.record("server")["group"]
            directory = Path(self.endpoint().removeprefix("unix://")).parent
            deadline = time.monotonic() + 1
            while directory.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            if directory.exists() and group != os.getpgrp():
                try:
                    os.killpg(group, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if directory.parent == Path("/tmp") and directory.name.startswith("zulip-codex."):
                    (directory / "server.sock").unlink(missing_ok=True)
                    directory.rmdir()
        for pid in self.processes().values():
            try:
                if Path(f"/proc/{pid}/cwd").resolve(strict=True) == self.work:
                    os.kill(pid, signal.SIGKILL)
            except (FileNotFoundError, ProcessLookupError):
                pass

    def processes(self):
        processes = {name: self.record(name)["pid"] for name in ("observer", "server", "listener", "grandchild")
                     if (self.work / name).exists()}
        if "server" in processes:
            processes["worker"] = self.record("server")["group"]
        return processes

    def endpoint(self):
        return self.await_file("server")["args"][2]

    def assert_request(self, number, text):
        request = self.await_file(f"request-{number}")
        self.assertEqual(request["method"], "thread/queue/add")
        message_id = request["params"]["clientUserMessageId"]
        self.assertEqual(str(uuid.UUID(message_id)), message_id)
        self.assertEqual(request["params"], {
            "threadId": THREAD, "clientUserMessageId": message_id,
            "input": [{"type": "text", "text": text, "text_elements": []}],
        })
        return message_id

    def assert_shutdown(self):
        directory = Path(self.endpoint().removeprefix("unix://")).parent
        self.wait_for(lambda: not directory.exists(),
                      "private socket directory removal")
        for name, pid in self.processes().items():
            self.wait_for(lambda: not process_running(pid), f"{name} process {pid} to stop")

    @unittest.skipUnless(shutil.which("websocat"), "requires the real websocat")
    def test_large_codex_message(self):
        self.launch(events=[started()])
        args = self.await_file("observer")["args"]
        event = started()
        event["params"]["thread"]["preview"] = ""
        event["params"]["thread"]["preview"] = "x" * (115721 - len(json.dumps(event)))
        frames = [json.dumps(event), json.dumps(status(THREAD, "idle"))]
        source = self.work / "frames"
        source.write_text("\n".join(frames) + "\n")
        endpoint = self.work / "frames.sock"
        with subprocess.Popen(["websocat", "--oneshot", "-u", "-t", "-B", "1048576",
                               "--linemode-strip-newlines", f"readfile:{source}", f"ws-u:unix-l:{endpoint.name}"],
                              cwd=self.work) as server:
            try:
                self.wait_for(endpoint.is_socket, "fixture socket")
                with (self.work / "received").open("w+") as output:
                    with subprocess.Popen(["websocat", *args[:-1], f"ws-c:unix:{endpoint.name}"], cwd=self.work,
                                          stdin=subprocess.PIPE, stdout=output) as observer:
                        try:
                            self.assertEqual(observer.wait(timeout=5), 0)
                        finally:
                            observer.kill()
                    output.seek(0)
                    self.assertEqual([json.loads(line) for line in output if line.strip()], [event, status(THREAD, "idle")])
            finally:
                server.kill()

    def test_cli(self):
        for args, valid in ((["--help"], True), (["resume"], False),
                            (["resume", "latest"], False), ([THREAD], False),
                            (["resume", THREAD, "prompt"], False)):
            with self.subTest(args=args):
                run = subprocess.run([self.launcher, *args], cwd=self.work, env=self.env,
                                     capture_output=True, text=True, timeout=3)
                self.assertEqual(run.returncode == 0, valid)
                self.assertIn("resume", run.stdout if valid else run.stderr)
                self.assertFalse((self.work / "server").exists())

    def test_new_session_forwards_only_notices_for_first_durable_user_thread(self):
        notice = "Zulip mention: https://realm.example/#narrow/id/42?tag=$(echo)&name='one'"
        second_notice = "Zulip topic reply: https://realm.example/#narrow/id/43"
        warning = "profile warning"
        self.launch(events=[status(OTHER, "idle"), started(OTHER, ephemeral=True),
                            started(OTHER, source="subagent"), started(), started(OTHER)],
                    lines=[warning, notice, second_notice], flags=["spawn-grandchild"])
        self.await_file("grandchild")
        tui = self.await_file("tui")
        self.assertEqual(tui["args"], ["--remote", self.endpoint()])
        self.assertEqual(tui["umask"], 0o027)
        self.assertEqual(self.record("server")["umask"], 0o027)
        private_directory = Path(self.endpoint().removeprefix("unix://")).parent
        self.assertEqual(stat.S_IMODE(private_directory.stat().st_mode), 0o700)
        self.assertEqual(self.await_file("listener")["args"], ["--codex", THREAD])
        first_id = self.assert_request(1, notice)
        self.assertNotEqual(self.assert_request(2, second_notice), first_id)
        self.assertFalse((self.work / "queue-cli").exists())
        self.assertFalse((self.work / "notice-in-argv").exists())
        self.assertIn(warning, self.stderr())
        (self.work / "exit-tui").touch()
        self.assertEqual(self.child.wait(timeout=5), 23)
        self.assert_shutdown()

    def test_killed_resume_stops_blocked_queue_and_listener(self):
        self.launch(["resume", THREAD], events=[started(OTHER), status(OTHER, "active"),
                    status(THREAD, "active")], lines=["Zulip mention: https://realm.example/#narrow/id/9"],
                    flags=["block-queue", "resist-term"])
        tui = self.await_file("tui")
        self.assertEqual(tui["args"], ["--remote", self.endpoint(), "resume", THREAD])
        self.assertEqual(tui["pid"], self.child.pid)
        self.assertEqual(self.await_file("listener")["args"], ["--codex", THREAD])
        self.assert_request(1, "Zulip mention: https://realm.example/#narrow/id/9")
        os.killpg(self.child.pid, signal.SIGKILL)
        self.child.wait(timeout=5)
        self.assert_shutdown()

    @unittest.skipUnless(sys.platform == "darwin", "requires Darwin supervisor")
    def test_killed_worker_stops_private_server(self):
        self.launch(events=[started()], flags=["spawn-grandchild"])
        self.await_file("listener")
        self.await_file("grandchild")
        os.kill(self.record("server")["group"], signal.SIGKILL)
        self.assert_shutdown()

    def test_resume_requires_loaded_status_for_requested_thread(self):
        self.launch(["resume", THREAD], events=[started(), status(THREAD, "notLoaded"),
                    status(OTHER, "idle")], flags=["close-observer"])
        self.assert_forwarding_stopped()
        self.assertFalse((self.work / "listener").exists())

    def assert_forwarding_stopped(self, timeout=6):
        self.wait_for(lambda: "forwarding stopped" in self.stderr(), "forwarding failure", timeout)
        self.assertIsNone(self.child.poll())
        endpoint = self.endpoint().removeprefix("unix://")
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(2)
            probe.connect(endpoint)

    def test_listener_failure_keeps_human_session_alive(self):
        self.launch(events=[started()], flags=["end-listener"])
        self.await_file("listener")
        self.assert_forwarding_stopped()

    def test_queue_failure_stops_delivery_and_keeps_human_session_alive(self):
        notices = [f"Zulip mention: https://realm.example/#narrow/id/{i}" for i in (7, 8)]
        self.launch(["resume", THREAD], events=[status(THREAD, "idle")],
                    lines=notices, flags=["reject-queue"])
        self.assert_forwarding_stopped()
        self.assertIn("Codex rejected the notice (error -1)", self.stderr())
        self.assert_request(1, notices[0])
        self.assertFalse((self.work / "request-2").exists())

    def test_missing_queue_acknowledgement_stops_without_retry(self):
        notice = "Zulip mention: https://realm.example/#narrow/id/11"
        self.launch(events=[started()], lines=[notice], flags=["block-queue"])
        self.assert_request(1, notice)
        self.assert_forwarding_stopped(timeout=25)
        self.assertIn("may already be queued", self.stderr())
        self.await_file("requests-ended")
        self.assertFalse((self.work / "request-2").exists())

    def test_handshake_failure_exits_before_starting_tui(self):
        self.launch(flags=["reject"])
        self.assertNotEqual(self.child.wait(timeout=5), 0)
        self.assertFalse((self.work / "tui").exists())
        self.assert_shutdown()


if __name__ == "__main__":
    unittest.main()
