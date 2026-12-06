import json
import os
from pathlib import Path
from contextlib import nullcontext
import select
import shlex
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

from codex_socket_fixture import Observer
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
    if program == "zulip-mention-listener":
        if args[0] != "--codex":
            if args[0] == "--codex-guard":
                record_process("guardian")
            if args[0] == "--codex-worker":
                record_process("observer")
            os.execv(EXECUTABLE, [sys.argv[0], *args])
        record_process("listener")
        for line in json.loads(Path("lines").read_text()):
            if line.startswith(("Zulip mention: ", "Zulip topic reply: ")):
                assert sys.stdin.buffer.read(1) == b"+"
            print(line, flush=True)
        if Path("end-listener").exists():
            sys.exit(1)
        signal.pause()
    elif args[0] == "app-server":
        if Path("check-stderr").exists():
            # Imports can reuse descriptor 2 after Python initializes its streams.
            record("closed-stderr", sys.__stderr__ is None)
        if Path("spawn-grandchild").exists() and os.fork() == 0:
            signal.alarm(90)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            record_process("grandchild")
            signal.pause()
            os._exit(0)
        if Path("resist-term").exists():
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if Path("hold-startup").exists():
            record_process("server")
            signal.pause()
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(args[args.index("--listen") + 1].removeprefix("unix://"))
            server.listen()
            record_process("server")
            if Path("fill-stderr").exists():
                if os.fork() == 0:
                    os.set_blocking(2, False)
                    try:
                        while True:
                            os.write(2, b"x" * 4096)
                    except BlockingIOError:
                        Path("stderr-blocked").touch()
                    finally:
                        os.set_blocking(2, True)
                    signal.pause()
                    os._exit(0)
                while not Path("stderr-blocked").exists():
                    time.sleep(0.01)
            if "EXTRA_FD" in os.environ:
                try:
                    extra = os.fstat(int(os.environ["EXTRA_FD"]))
                except OSError:
                    extra = None
                record("inherited", extra is not None and os.path.samestat(extra, Path("extra").stat()))
            connection, _ = server.accept()
            observer = Observer(connection)
            try:
                request = observer.request()
                assert request["method"] == "initialize"
                record("handshake", request["id"])
                if Path("reject").exists():
                    observer.send({"id": request["id"], "error": {"code": -1}})
                else:
                    observer.send({"id": request["id"], "result": {}})
                    assert observer.request()["method"] == "initialized"
                    while not Path("tui").exists():
                        time.sleep(0.01)
                    for event in json.loads(Path("events").read_text()):
                        observer.send(event)
                    if not Path("close-observer").exists():
                        index = 0
                        first_id = None
                        while True:
                            request = observer.request()
                            index += 1
                            record(f"request-{index}", request)
                            if Path("stale-queue").exists() and index == 2:
                                observer.send({"id": first_id, "result": {}})
                                if select.select([connection], [], [], 0.6)[0]:
                                    record("premature-request", observer.request())
                                record("sent-stale", True)
                                while not Path("allow-ack").exists():
                                    time.sleep(0.01)
                            if index == 1:
                                first_id = request["id"]
                            if Path("block-queue").exists():
                                if Path("send-traffic").exists():
                                    while True:
                                        try:
                                            observer.send({"method": "other"})
                                        except (BrokenPipeError, ConnectionResetError):
                                            raise EOFError from None
                                        if select.select([connection], [], [], 0.2)[0]:
                                            index += 1
                                            record(f"request-{index}", observer.request())
                                continue
                            response = {"result": {}}
                            if Path("reject-queue").exists():
                                response = {"error": {"code": -1, "message": "queue unavailable"}}
                            observer.send({"id": 999, "result": {}})
                            observer.send({"id": request["id"], **response})
            except (EOFError, ConnectionResetError, BrokenPipeError):
                record("requests-ended", True)
            finally:
                observer.close()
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
        shutil.copy2(BIN / "zulip-codex", self.launcher)
        for name in ("codex", "zulip-mention-listener"):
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

    def launch(self, args=(), events=(), lines=(), flags=(), block_term=False, restore_signals=True, stderr=None, pass_fds=(),
               close_stderr=False):
        for flag in flags:
            (self.work / flag).touch()
        (self.work / "events").write_text(json.dumps(events))
        (self.work / "lines").write_text(json.dumps(lines))
        def before_exec():
            if block_term:
                signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
            if close_stderr:
                os.close(2)

        (self.work / "stderr").touch()
        with (nullcontext(stderr) if stderr is not None else (self.work / "stderr").open("w")) as err:
            self.child = subprocess.Popen(
                [self.launcher, *args], cwd=self.work, env=self.env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, pass_fds=pass_fds,
                start_new_session=True, umask=0o027, restore_signals=restore_signals,
                preexec_fn=before_exec if block_term or close_stderr else None,
            )
        self.addCleanup(self.stop_children)

    def stop_children(self):
        self.child.kill()
        self.child.wait(timeout=5)
        server = self.work / "server"
        if server.exists():
            group = self.record("server")["group"]
            directory = Path(self.endpoint().removeprefix("unix://")).parent
            deadline = time.monotonic() + 4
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

    def test_large_codex_message(self):
        notice = "Zulip mention: https://realm.example/#narrow/id/57"
        event = started()
        event["params"]["thread"]["preview"] = ""
        event["params"]["thread"]["preview"] = "x" * (115721 - len(json.dumps(event)))
        irrelevant = {"params": {"text": "y" * 1_500_000}, "method": "item/output"}
        self.launch(events=[irrelevant, event], lines=[notice])
        self.assert_request(1, notice)

    def test_final_notices_are_delivered_before_listener_exit(self):
        notices = [f"Zulip mention: https://realm.example/#narrow/id/{i}" for i in (3, 4)]
        self.launch(events=[started()], lines=notices, flags=["end-listener"])
        for i, notice in enumerate(notices, start=1):
            self.assert_request(i, notice)
        self.assert_forwarding_stopped()

    def test_stale_ack_does_not_release_the_next_notice(self):
        notices = [f"Zulip mention: https://realm.example/#narrow/id/{i}" for i in (3, 4, 5)]
        self.launch(events=[started()], lines=notices, flags=["stale-queue"])
        self.await_file("sent-stale")
        self.assertFalse((self.work / "premature-request").exists())
        self.assertNotEqual(self.record("request-1")["id"], self.record("request-2")["id"])
        (self.work / "allow-ack").touch()
        self.assert_request(3, notices[2])

    def test_oversized_listener_line_stops_forwarding(self):
        self.launch(events=[started()], lines=["Zulip mention: https://" + "x" * 70000])
        self.assert_forwarding_stopped()
        self.assertIn("oversized notice", self.stderr())

    def test_invalid_selected_thread_keeps_tui(self):
        self.launch(events=[started("invalid")])
        self.assert_forwarding_stopped()
        self.assertFalse((self.work / "listener").exists())

    def test_cli(self):
        for args, valid in ((["--help"], True), (["resume"], False),
                            (["resume", "latest"], False), ([THREAD], False),
                            (["resume", THREAD, "prompt"], False), (["--ponyhelp"], False)):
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
                            started(OTHER, source="subagent"), started(OTHER, source=None),
                            started(OTHER, source="x"*300), started(), started(OTHER)],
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
        self.wait_for(lambda: warning in self.stderr(), "profile warning on stderr")
        (self.work / "exit-tui").touch()
        self.assertEqual(self.child.wait(timeout=5), 23)
        self.assert_shutdown()

    def test_start_with_closed_stderr(self):
        self.launch(flags=["check-stderr"], close_stderr=True)
        self.await_file("tui")
        self.assertTrue(self.record("closed-stderr"))
        (self.work / "exit-tui").touch()
        self.assertEqual(self.child.wait(timeout=5), 23)
        self.assert_shutdown()

    def test_stderr_backpressure_does_not_block_ready(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        os.set_blocking(write_fd, False)
        try:
            while True:
                os.write(write_fd, b"x" * 4096)
        except BlockingIOError:
            pass
        finally:
            os.set_blocking(write_fd, True)
        self.launch(flags=["fill-stderr"], stderr=write_fd)
        self.await_file("tui")
        self.assertTrue((self.work / "stderr-blocked").exists())
        self.child.kill()
        self.child.wait(timeout=3)
        self.assert_shutdown()

    def test_background_server_drops_unrelated_descriptors(self):
        with (self.work / "extra").open("w") as extra:
            self.env["EXTRA_FD"] = str(extra.fileno())
            self.launch(pass_fds=(extra.fileno(),))
            self.await_file("tui")
            self.assertFalse(self.await_file("inherited"))

    def test_terminal_inherits_signal_state(self):
        program = self.launcher.parent / "codex"
        program.rename(program.with_suffix(".py"))
        source = self.work / "terminal.c"
        source.write_text(
            "#include <signal.h>\n#include <stdio.h>\n#include <string.h>\n#include <unistd.h>\n"
            "int main(int argc, char **argv) {\n"
            " if (argc > 1 && strcmp(argv[1], \"app-server\") == 0) {\n"
            "   argv[0] = \"real-codex/codex\"; execv(argv[0], argv); return 1; }\n"
            " struct sigaction action; sigset_t mask;\n"
            " if (sigaction(SIGPIPE, NULL, &action) || sigprocmask(SIG_BLOCK, NULL, &mask)) return 1;\n"
            " FILE *f = fopen(\"terminal-signals\", \"w\"); if (!f) return 1;\n"
            " fprintf(f, \"%d %d\", action.sa_handler == SIG_IGN, sigismember(&mask, SIGTERM));\n"
            " return fclose(f); }\n")
        fake_dir = self.work / "real-codex"
        fake_dir.mkdir()
        program.with_suffix(".py").rename(fake_dir / "codex")
        subprocess.run([*shlex.split(os.environ.get("CC", "cc")), str(source), "-o", str(program)], check=True)
        for restore, ignored in ((True, 0), (False, 1)):
            with self.subTest(restore=restore):
                self.launch(block_term=True, restore_signals=restore)
                self.assertEqual(self.child.wait(timeout=8), 0, self.stderr())
                self.assertEqual((self.work / "terminal-signals").read_text(), f"{ignored} 1")
                self.assert_shutdown()

    def test_killed_resume_stops_blocked_queue_and_listener(self):
        self.launch(["resume", THREAD.upper()], events=[started(OTHER), status(OTHER, "active"),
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

    def test_owner_killed_before_socket_ready(self):
        self.launch(flags=["spawn-grandchild", "hold-startup"])
        self.await_file("server")
        self.await_file("grandchild")
        self.child.kill()
        self.child.wait(timeout=3)
        self.assert_shutdown()
        self.assertFalse((self.work / "tui").exists())

    def test_guardian_termination_stops_private_group(self):
        self.launch(flags=["spawn-grandchild"], block_term=True)
        self.await_file("tui")
        self.await_file("grandchild")
        os.kill(self.await_file("guardian")["pid"], signal.SIGTERM)
        self.assert_shutdown()
        self.assertIsNone(self.child.poll())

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
            try:
                probe.connect(endpoint)
            except OSError as error:
                self.fail(f"Cannot reach the app server ({error}). {self.stderr()}")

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
        self.launch(events=[started()], lines=[notice], flags=["block-queue", "send-traffic"])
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
