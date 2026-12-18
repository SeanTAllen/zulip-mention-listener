import base64
import hashlib
import json
import os
from pathlib import Path
import queue
import select
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from scripted_zulip import EXECUTABLE, TEST_KEY, ScriptedZulip, message_event, start_server, write_profile


LEGACY = os.environ.get("ZML_LEGACY_BINDING")


def digest(session):
    return hashlib.sha256(f"claude:{session}".encode()).hexdigest().encode()


def environment(home):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), CLAUDE_PID=str(os.getpid()))
    env.pop("CODEX_THREAD_ID", None)
    return env


def binding_cwd(executable, env):
    if os.name == "nt" and executable == LEGACY:
        return env["HOME"]
    return None


def hook(env, action, session, executable=EXECUTABLE, check=True):
    return subprocess.run([executable, "--claude-" + action], env=dict(env, CLAUDE_CODE_SESSION_ID=session),
                          cwd=binding_cwd(executable, env), capture_output=True, check=check, timeout=12)


class BindingHooks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = environment(self.home)
        self.directory = self.home / ".config/pony-zulip/claude-monitors"

    def record(self):
        record, = self.directory.iterdir()
        return record

    def test_prompt_only_recovers_an_explicit_pause(self):
        self.assertEqual(hook(self.env, "prompt", "A").stdout, b"")
        record = self.record()
        self.assertEqual(record.read_bytes(), b"")
        hook(self.env, "start", "A")
        active = record.read_bytes()
        for session in ("A", "B"):
            self.assertEqual(hook(self.env, "prompt", session).stdout, b"")
            self.assertEqual(record.read_bytes(), active)
        record.write_bytes(b"damaged")
        self.assertNotEqual(hook(self.env, "prompt", "B", check=False).returncode, 0)
        self.assertEqual(record.read_bytes(), b"damaged")

    def test_recovery_without_a_process_owner(self):
        env = dict(self.env, CLAUDE_PID="")
        for action in ("prompt", "resume"):
            self.assertEqual(hook(env, action, "A").stdout, b"")
        self.assertFalse(self.directory.exists())

    def test_empty_home_does_not_use_account_directory(self):
        env = dict(self.env, CLAUDE_PID="", HOME="")
        result = hook(env, "prompt", "A", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"home directory", result.stderr)
        del env["HOME"]
        if os.name != "nt":
            import pwd
            try:
                if not pwd.getpwuid(os.getuid()).pw_dir:
                    return
            except KeyError:
                return
        self.assertEqual(hook(env, "prompt", "A").stdout, b"")

    def test_missing_profile_on_resume_and_after_pause(self):
        hook(self.env, "start", "A")
        for action in ("resume", "prompt"):
            with self.subTest(action=action):
                hook(self.env, "end", "A")
                result = hook(self.env, action, "A")
                warning = json.loads(result.stdout)["systemMessage"]
                self.assertIn("zulip-enroll", warning)
                self.assertIn("display name", warning)
                self.assertIn("import", warning)
                active = self.record().read_bytes()
                self.assertEqual(hook(self.env, "resume", "A").stdout, result.stdout)
                self.assertEqual(self.record().read_bytes(), active)
                self.assertTrue(self.record().read_bytes().endswith(b" " + digest("A")))
                self.assertEqual(hook(self.env, "prompt", "A").stdout, b"")

    def check_enrolled(self):
        profile = self.home / ".config/pony-zulip/sessions" / digest("A").decode() / "zuliprc"
        profile.parent.mkdir(parents=True)
        write_profile(profile, "https://example.invalid")
        self.assertEqual(hook(self.env, "resume", "A").stdout, b"")
        record = self.record()
        active = record.read_bytes()
        self.assertTrue(active.endswith(b" " + digest("A")))
        hook(self.env, "end", "A")
        self.assertEqual(hook(self.env, "prompt", "A").stdout, b"")
        recovered = record.read_bytes()
        self.assertTrue(recovered.endswith(b" " + digest("A")))
        self.assertNotEqual(recovered, active)

    def test_enrolled_recovery(self):
        self.check_enrolled()

    @unittest.skipUnless(os.name == "nt", "Windows enrollment directory")
    def test_enrolled_recovery_with_separate_shell_home(self):
        shell = self.home / "shell"
        self.env["HOME"] = str(shell)
        self.directory = shell / ".config/pony-zulip/claude-monitors"
        self.check_enrolled()

    def test_record_transitions_and_in_place_updates(self):
        hook(self.env, "end", "A")
        with self.record().open("rb", buffering=0) as reader:
            def read():
                reader.seek(0)
                return reader.read()
            self.assertEqual(read(), b"")
            hook(self.env, "start", "A")
            active = read()
            self.assertRegex(active, b"^[0-9a-f]{32} " + digest("A") + b"\\Z")
            hook(self.env, "start", "A")
            hook(self.env, "end", "B")
            self.assertEqual(read(), active)
            hook(self.env, "end", "A")
            paused = read()
            self.assertRegex(paused, br"^[0-9a-f]{32} -\Z")
            self.assertNotEqual(paused[:32], active[:32])
            hook(self.env, "start", "A")
            resumed = read()
            self.assertEqual(resumed[32:], active[32:])
            self.assertNotIn(resumed[:32], [paused[:32], active[:32]])

    @unittest.skipUnless(os.name == "nt", "Windows drive roots")
    def test_binding_from_drive_root(self):
        command = [EXECUTABLE, "--claude-start"]
        env = dict(self.env, CLAUDE_CODE_SESSION_ID="A")
        subprocess.run(command, cwd=self.home.anchor, env=env, check=True, timeout=12)
        self.assertEqual(self.record().read_bytes()[33:], digest("A"))

    def test_binding_directory_is_a_file(self):
        self.directory.parent.mkdir(parents=True)
        self.directory.write_bytes(b"existing")
        self.assertNotEqual(hook(self.env, "start", "A", check=False).returncode, 0)
        self.assertEqual(self.directory.read_bytes(), b"existing")

    def test_hook_uses_existing_file_lock(self):
        hook(self.env, "start", "A")
        path = self.record()
        seeded = b"a" * 32 + b" " + digest("B")
        with path.open("r+b", buffering=0) as record:
            if os.name == "nt":
                import msvcrt
                def lock():
                    msvcrt.locking(record.fileno(), msvcrt.LK_LOCK, 1)
                def unlock():
                    record.seek(0)
                    msvcrt.locking(record.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                def lock():
                    fcntl.flock(record.fileno(), fcntl.LOCK_EX)
                def unlock():
                    fcntl.flock(record.fileno(), fcntl.LOCK_UN)
            lock()
            proc = None
            try:
                proc = subprocess.Popen([EXECUTABLE, "--claude-end"],
                                        env=dict(self.env, CLAUDE_CODE_SESSION_ID="B"),
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                with self.assertRaises(subprocess.TimeoutExpired):
                    proc.wait(0.5)
                record.seek(0)
                record.write(seeded)
            finally:
                unlock()
                if proc is not None:
                    try:
                        out, err = proc.communicate(timeout=10)
                        self.assertEqual(proc.returncode, 0, err or out)
                    finally:
                        proc.kill()
                        proc.wait(5)
            record.seek(0)
            self.assertRegex(record.read(), br"^[0-9a-f]{32} -\Z")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux procfs")
    def test_process_name_with_a_closing_parenthesis(self):
        script = ("from pathlib import Path; import sys; "
                  "Path('/proc/self/comm').write_bytes(b'worker ) (\\n'); "
                  "print('ready', flush=True); sys.stdin.read()")
        with subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as owner:
            try:
                self.assertEqual(owner.stdout.readline(), b"ready\n")
                proc = Path(f"/proc/{owner.pid}/stat").read_bytes()
                self.assertIn(b"worker ) (", proc)
                stamp = int(proc[proc.rfind(b")") + 2:].split()[19])
                hook(dict(self.env, CLAUDE_PID=str(owner.pid)), "start", "A")
                self.assertEqual(self.record().name, f"{owner.pid}-{stamp}")
            finally:
                owner.communicate(timeout=5)

    def test_damaged_records(self):
        hook(self.env, "start", "A")
        record = self.record()
        active = record.read_bytes()
        for bad in (active[:-1], active + b"\0", active + b"\n", b"G" + active[1:],
                    active[:32] + b":" + active[33:], active[:33] + b"X" + active[34:],
                    active[:32] + b" +", active[:32] + b" -\n"):
            with self.subTest(bad=bad):
                record.write_bytes(bad)
                self.assertNotEqual(hook(self.env, "end", "A", check=False).returncode, 0)
                self.assertEqual(record.read_bytes(), bad)
                hook(self.env, "start", "A")
                self.assertRegex(record.read_bytes(), br"^[0-9a-f]{32} " + digest("A") + br"\Z")

    def test_simultaneous_starts_and_late_end(self):
        with subprocess.Popen([EXECUTABLE, "--claude-start"], env=dict(self.env, CLAUDE_CODE_SESSION_ID="A")) as a:
            hook(self.env, "start", "B")
            self.assertEqual(a.wait(12), 0)
        record = self.record()
        winner = record.read_bytes()
        self.assertIn(winner[33:], [digest("A"), digest("B")])
        hook(self.env, "end", "B" if winner[33:] == digest("A") else "A")
        self.assertEqual(record.read_bytes(), winner)

    @unittest.skipUnless(os.name == "nt", "Windows process access rights")
    def test_cleanup_with_query_only_access(self):
        subprocess.run([sys.executable, Path(__file__).with_name("windows_binding_owner.py")],
                       check=True, timeout=45)

    def test_cleanup_checks_owner_birth(self):
        code = "import sys; sys.stdin.buffer.read(); sys.exit(259)"
        with subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE) as owner:
            try:
                other = dict(self.env, CLAUDE_PID=str(owner.pid))
                hook(other, "start", "B")
                gone = self.record()
                hook(self.env, "start", "A")
                live, = [p for p in self.directory.iterdir() if p != gone]
                pid, stamp = live.name.split("-")
                mismatch = self.directory / f"{pid}-{int(stamp) + 1}"
                unrelated = self.directory / "unknown-file"
                lookalike = self.directory / (mismatch.name + ".bak")
                lookalike.touch()
                mismatch.touch()
                unrelated.touch()
                original = live.read_bytes()
                hook(dict(self.env, CLAUDE_PID="000" + pid), "start", "A")
                self.assertEqual(live.read_bytes(), original)
            finally:
                owner.communicate(timeout=10)
        # Keep the Windows process handle open while the monitor checks it.
        with subprocess.Popen([EXECUTABLE, "--claude"], env=dict(self.env, CLAUDE_CODE_SESSION_ID="A"),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as monitor:
            try:
                deadline = time.monotonic() + 8
                while (gone.exists() or mismatch.exists()) and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(set(self.directory.iterdir()), {live, unrelated, lookalike})
                self.assertEqual(owner.returncode, 259 if os.name == "nt" else 3)
            finally:
                monitor.kill()
                monitor.communicate(timeout=8)


class BindingSwitch(ScriptedZulip):
    def first_notice(self, monitor):
        lines = queue.Queue()
        reader = threading.Thread(target=lambda: lines.put(monitor.stdout.readline()), daemon=True)
        reader.start()
        try:
            return lines.get(timeout=10).decode().strip()
        except queue.Empty:
            monitor.kill()
            raise
        finally:
            reader.join(5)

    def switch(self, monitor_command, hook_command):
        with tempfile.TemporaryDirectory() as name:
            home = Path(name)
            env = environment(home)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(self.cert, self.folder / "key.pem")
            other = start_server(self.addCleanup, tls)
            for sid, site in (("A", self.site), ("B", other.site)):
                profile = home / ".config/pony-zulip/sessions" / digest(sid).decode() / "zuliprc"
                profile.parent.mkdir(parents=True)
                write_profile(profile, site, ca=self.cert)
            entered, release = threading.Event(), threading.Event()
            def held():
                entered.set()
                release.wait(25)
                return None
            identity = (200, {"is_bot": True, "user_id": 21})
            self.server.actions = [identity, (200, {"queue_id": "old", "last_event_id": -1}), held]
            other.actions = [identity, (200, {"queue_id": "new", "last_event_id": -1}),
                             (200, {"events": [message_event(message_id=902)]})]
            hook(env, "start", "A", hook_command)
            with subprocess.Popen([monitor_command, "--claude"], env=dict(env, CLAUDE_CODE_SESSION_ID="A"),
                                  cwd=binding_cwd(monitor_command, env),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as monitor:
                try:
                    self.assertTrue(entered.wait(10))
                    hook(env, "start", "B", hook_command)
                    hook(env, "end", "A", hook_command)
                    self.assertEqual(self.first_notice(monitor), "Zulip mention: " + other.site + "/#narrow/id/902")
                finally:
                    release.set()
                    monitor.kill()
                    monitor.communicate(timeout=8)

    def test_full_pipe_retry_checks_generation(self):
        if os.name == "nt":
            self.skipTest("requires a POSIX nonblocking pipe")
        home = self.folder / "stalled-pipe"
        env = dict(os.environ, HOME=str(home), CLAUDE_PID=str(os.getpid()),
                   CLAUDE_CODE_SESSION_ID="full-output")
        env.pop("CODEX_THREAD_ID", None)
        digest = hashlib.sha256(b"claude:full-output").hexdigest()
        profile = home / ".config/pony-zulip/sessions" / digest / "zuliprc"
        profile.parent.mkdir(parents=True)
        write_profile(profile, self.site, ca=self.cert)
        digest = hashlib.sha256(b"claude:replacement").hexdigest()
        replacement = home / ".config/pony-zulip/sessions" / digest / "zuliprc"
        replacement.parent.mkdir()
        write_profile(replacement, self.site, ca=self.cert)
        identity = (200, {"is_bot": True, "user_id": 21})
        self.server.actions = [identity, (200, {"queue_id": "old", "last_event_id": -1}),
                               (200, {"events": [message_event(message_id=901)]}),
                               identity, (200, {"queue_id": "new", "last_event_id": -1}),
                               (200, {"events": [message_event(message_id=902)]})]
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        os.set_blocking(write_fd, False)
        for chunk in (b"x" * 4096, b"x"):
            try:
                while os.write(write_fd, chunk):
                    pass
            except BlockingIOError:
                pass
        os.set_blocking(write_fd, True)
        subprocess.run([EXECUTABLE, "--claude-start"], env=env, check=True, timeout=5)
        with subprocess.Popen([EXECUTABLE, "--claude"], env=env, stdout=write_fd,
                              stderr=subprocess.PIPE) as process:
            try:
                deadline = time.monotonic() + 8
                # The monitor sets O_NONBLOCK on the shared descriptor at its first write attempt.
                while os.get_blocking(write_fd) and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertFalse(os.get_blocking(write_fd), "monitor did not attempt the old notice")
                subprocess.run([EXECUTABLE, "--claude-start"], env=dict(env, CLAUDE_CODE_SESSION_ID="replacement"),
                               check=True, timeout=5)
                output = bytearray()
                deadline = time.monotonic() + 8
                while b"\n" not in output:
                    timeout = deadline - time.monotonic()
                    self.assertTrue(timeout > 0 and select.select([read_fd], [], [], timeout)[0],
                                    "no replacement notice")
                    output.extend(os.read(read_fd, 16384))
                first, _, _ = output.lstrip(b"x").partition(b"\n")
                self.assertEqual(first.decode(), "Zulip mention: " + self.site + "/#narrow/id/902")
            finally:
                process.kill()
                process.wait()

    def test_generation_only_change_discards_old_response(self):
        with tempfile.TemporaryDirectory() as name:
            home = Path(name)
            env = environment(home)
            profile = home / ".config/pony-zulip/sessions" / digest("A").decode() / "zuliprc"
            profile.parent.mkdir(parents=True)
            write_profile(profile, self.site, ca=self.cert)
            entered, release = threading.Event(), threading.Event()
            def held():
                entered.set()
                release.wait(20)
                return 200, {"events": [message_event(message_id=901)]}
            identity = (200, {"is_bot": True, "user_id": 21})
            self.server.actions = [identity, (200, {"queue_id": "old", "last_event_id": -1}), held,
                                   identity, (200, {"queue_id": "new", "last_event_id": -1}),
                                   (200, {"events": [message_event(message_id=902)]})]
            hook(env, "start", "A")
            path, = (home / ".config/pony-zulip/claude-monitors").iterdir()
            with subprocess.Popen([EXECUTABLE, "--claude"], env=dict(env, CLAUDE_CODE_SESSION_ID="A"),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as monitor:
                try:
                    self.assertTrue(entered.wait(10))
                    with path.open("r+b", buffering=0) as record:
                        if os.name == "nt":
                            import msvcrt
                            msvcrt.locking(record.fileno(), msvcrt.LK_LOCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(record.fileno(), fcntl.LOCK_EX)
                        old = record.read()
                        record.seek(0)
                        record.write((b"a" if old[:1] != b"a" else b"b") + old[1:])
                    release.set()
                    self.assertEqual(self.first_notice(monitor), "Zulip mention: " + self.site + "/#narrow/id/902")
                finally:
                    release.set()
                    monitor.kill()
                    monitor.communicate(timeout=8)

    def test_prompt_after_logout_waits_for_new_conversation(self):
        with tempfile.TemporaryDirectory() as name:
            home = Path(name)
            env = environment(home)
            sessions = home / ".config/pony-zulip/sessions"

            def profile(session):
                return sessions / digest(session).decode() / "zuliprc"

            entered, release = threading.Event(), threading.Event()

            def held():
                entered.set()
                release.wait(15)
                return None

            profile("A").parent.mkdir(parents=True)
            write_profile(profile("A"), self.site, ca=self.cert)
            hook(env, "start", "A")
            identity = (200, {"is_bot": True, "user_id": 21})
            self.server.actions = [identity, (200, {"queue_id": "old", "last_event_id": -1}), held,
                                   identity, (200, {"queue_id": "new", "last_event_id": -1}),
                                   (200, {"events": [message_event(message_id=902)]})]
            with subprocess.Popen([EXECUTABLE, "--claude"], env=dict(env, CLAUDE_CODE_SESSION_ID="A"),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as monitor:
                try:
                    self.assertTrue(entered.wait(8))
                    hook(env, "end", "A")
                    result = hook(env, "prompt", "B")
                    self.assertIn("zulip-enroll", json.loads(result.stdout)["systemMessage"])
                    self.assertFalse(profile("B").parent.exists())
                    profile("B").parent.mkdir()
                    staged = profile("B").with_suffix(".tmp")
                    write_profile(staged, self.site, email="second@example.com", ca=self.cert)
                    staged.replace(profile("B"))
                    release.set()
                    self.assertEqual(self.first_notice(monitor), "Zulip mention: " + self.site + "/#narrow/id/902")
                    registrations = [r[3] for r in self.server.seen if r[1].endswith("/register")]
                    expected = ["Basic " + base64.b64encode(f"{email}:{TEST_KEY}".encode()).decode()
                                for email in ("test@example.com", "second@example.com")]
                    self.assertEqual(registrations, expected)
                finally:
                    release.set()
                    monitor.kill()
                    monitor.communicate(timeout=8)

    def test_switch_cancels_pending_poll(self):
        self.switch(EXECUTABLE, EXECUTABLE)

    @unittest.skipUnless(LEGACY, "set ZML_LEGACY_BINDING to the shipped listener")
    def test_shipped_hook_with_new_monitor(self):
        self.switch(EXECUTABLE, LEGACY)

    @unittest.skipUnless(LEGACY, "set ZML_LEGACY_BINDING to the shipped listener")
    def test_new_hook_with_shipped_monitor(self):
        self.switch(LEGACY, EXECUTABLE)
