import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from process_status import process_running
from scripted_zulip import EXECUTABLE, ScriptedZulip, message_event


ADAPTER = EXECUTABLE.with_name("zulip-agy")
CONVERSATION = "6454762b-5e73-4500-900d-d94ad6217491"
BOT = "Night Shift Bot"

FAKE_COMMAND = """
import json
import os
from pathlib import Path
import sys
import time

import subprocess

name = Path(sys.argv[0]).name
if os.environ.get("GRANDCHILD") == name:
    grand = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(45)"])
    Path("grand.tmp").write_text(str(grand.pid))
    Path("grand.tmp").rename("grandchild")
if os.environ.get("READ_INPUT") and name == "zulip-enroll":
    Path("enroll.input").write_text(sys.stdin.read())

with open(name + ".jsonl", "a") as log:
    print(json.dumps(sys.argv[1:]), file=log)
if name == "zulip-enroll":
    if os.environ.get("HOLD_ENROLLMENT"):
        Path("enroll.tmp").write_text(str(os.getpid()))
        Path("enroll.tmp").rename("enrolling")
        while not Path("release").exists():
            time.sleep(0.01)
    print(os.environ["PROFILE"])
    sys.exit(int(os.environ.get("ENROLL_STATUS", "0")))
if os.environ.get("HOLD_SEND"):
    Path("sender.tmp").write_text(str(os.getpid()))
    Path("sender.tmp").rename("sending")
    time.sleep(30)
print("sender response")
print("sender-private-diagnostic", file=sys.stderr)
sys.exit(int(os.environ.get("SEND_STATUS", "0")))
"""


class AntigravityAdapter(ScriptedZulip):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.adapter = self.work / "zulip-agy"
        shutil.copy2(ADAPTER, self.adapter)
        shutil.copy2(EXECUTABLE, self.work / EXECUTABLE.name)
        for name in ("zulip-enroll", "agentapi"):
            program = self.work / name
            program.write_text(f"#!{sys.executable}\n" + FAKE_COMMAND)
            program.chmod(0o700)
        self.env = {
            "PATH": temp.name + os.pathsep + os.environ["PATH"],
            "HOME": temp.name,
            "ANTIGRAVITY_CONVERSATION_ID": CONVERSATION,
            "ANTIGRAVITY_LS_ADDRESS": "fixture",
            "ANTIGRAVITY_CSRF_TOKEN": "test-token",
            "PROFILE": str(self.path),
        }

    def calls(self, command):
        path = self.work / (command + ".jsonl")
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def launch(self, *args, stdin=subprocess.DEVNULL, **env):
        child = subprocess.Popen(
            [self.adapter, *args], cwd=self.work, env={**self.env, **env},
            stdin=stdin, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True,
        )

        def stop():
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=5)
            child.stdout.close()
            child.stderr.close()

        self.addCleanup(stop)
        return child

    def finish(self, child):
        stdout, stderr = child.communicate(timeout=8)
        return child.returncode, stdout, stderr

    def hold_enrollment(self):
        owner = self.launch(BOT, HOLD_ENROLLMENT="1")
        deadline = time.monotonic() + 5
        while not (self.work / "enrolling").exists():
            self.assertLess(time.monotonic(), deadline, "Enrollment did not start")
            time.sleep(0.01)
        return owner

    def register(self, queue):
        return 200, {"queue_id": queue, "last_event_id": -1}

    def notice(self, message_id, conversation=CONVERSATION):
        return ["send-message", conversation, f"Zulip mention: {self.site}/#narrow/id/{message_id}"]

    def test_forward_topic_reply(self):
        self.server.feature_level = 371
        event = dict(message_event(message_id=759), flags=[])
        self.server.actions = [(200, {"is_bot": True, "user_id": 21}),
                               (200, {"queue_id": "q", "events": []}),
                               (200, {"events": [event, message_event(21, 760)]}), (200, {"messages": [{"id": 700, "sender_id": 21}]}), (418, {})]
        code, _, err = self.finish(self.launch(BOT))
        self.assertIn("418", err)
        self.assertEqual(self.calls("agentapi"), [
            ["send-message", CONVERSATION, f"Zulip topic reply: {self.site}/#narrow/id/759"], self.notice(760)])

    def test_cli_validates_arguments_and_context_before_enrollment(self):
        code, out, _ = self.finish(self.launch("--help", ANTIGRAVITY_CONVERSATION_ID=""))
        self.assertEqual(code, 0)
        self.assertIn("run_command", out)
        for args in [(), ("",), ("two", "names")]:
            with self.subTest(args=args):
                code, _, err = self.finish(self.launch(*args))
                self.assertEqual(code, 2)
                self.assertIn("Usage", err)
        for env in [{"ANTIGRAVITY_CONVERSATION_ID": ""},
                    {"ANTIGRAVITY_CONVERSATION_ID": "../wrong"},
                    {"ANTIGRAVITY_LS_ADDRESS": ""}, {"ANTIGRAVITY_CSRF_TOKEN": ""}]:
            with self.subTest(env=env):
                code, _, err = self.finish(self.launch(BOT, **env))
                self.assertNotEqual(code, 0)
                self.assertIn("run_command", err)
        self.assertEqual(self.calls("zulip-enroll"), [])

    def test_duplicate_during_enrollment_uses_one_queue_and_sends_once(self):
        self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("first"),
                               (200, {"events": [message_event(message_id=758)]}), (418, {})]
        owner = self.hold_enrollment()
        code, _, err = self.finish(self.launch(BOT))
        self.assertNotEqual(code, 0)
        self.assertIn("already", err)
        self.assertEqual(self.calls("zulip-enroll"), [["--session", f"antigravity:{CONVERSATION}", "--", BOT]])
        self.assertEqual(self.server.seen, [])
        (self.work / "release").touch()
        code, out, err = self.finish(owner)
        self.assertNotEqual(code, 0)
        self.assertIn("418", err)
        self.assertEqual(out, "")
        self.assertEqual([path for _, path, _, _ in self.server.seen].count("/api/v1/register"), 1)
        self.assertEqual(self.calls("agentapi"), [self.notice(758)])

    def test_other_conversation_can_listen_from_same_directory(self):
        other = "0e58c751-e973-4145-a9b5-b3eff3b19e6a"
        owner = self.hold_enrollment()
        self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("other"),
                               (200, {"events": [message_event(message_id=402)]}), (418, {})]
        _, _, err = self.finish(self.launch(BOT, ANTIGRAVITY_CONVERSATION_ID=other))
        self.assertIn("418", err)
        self.assertEqual(self.calls("agentapi"), [self.notice(402, other)])
        self.assertEqual(self.calls("zulip-enroll"), [
            ["--session", f"antigravity:{CONVERSATION}", "--", BOT],
            ["--session", f"antigravity:{other}", "--", BOT],
        ])
        (self.work / "release").touch()
        self.finish(owner)

    def test_killed_adapter_releases_blocked_enrollment(self):
        owner = self.hold_enrollment()
        self.kill_and_check_helper(owner, int((self.work / "enrolling").read_text()))
        owner.communicate(timeout=5)

        self.server.actions = [(418, {})]
        code, _, err = self.finish(self.launch(BOT))
        self.assertNotEqual(code, 0)
        self.assertIn("418", err)
        self.assertEqual(len(self.calls("zulip-enroll")), 2)

    def test_interrupt_during_enrollment_reports_failure(self):
        owner = self.hold_enrollment()
        owner.send_signal(signal.SIGINT)
        owner.communicate(timeout=6)
        self.assertNotEqual(owner.returncode, 0)
        self.assertEqual(self.server.seen, [])

    def test_failed_enrollment_releases_conversation(self):
        code, _, _ = self.finish(self.launch(BOT, ENROLL_STATUS="23"))
        self.assertNotEqual(code, 0)
        self.assertEqual(self.server.seen, [])
        self.server.actions = [(418, {})]
        code, _, err = self.finish(self.launch(BOT))
        self.assertNotEqual(code, 0)
        self.assertIn("418", err)
        self.assertEqual(len(self.calls("zulip-enroll")), 2)
        self.assertEqual(self.calls("agentapi"), [])

    def test_queue_gap_is_a_diagnostic_and_delivery_continues(self):
        self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("lost"),
                               (400, {"code": "BAD_EVENT_QUEUE_ID"}), self.register("fresh"),
                               (200, {"events": [message_event(message_id=389)]}), (418, {})]
        code, out, err = self.finish(self.launch(BOT))
        self.assertNotEqual(code, 0)
        self.assertIn("lost its event queue", err)
        self.assertIn("418", err)
        self.assertEqual(out, "")
        self.assertEqual(self.calls("agentapi"), [self.notice(389)])

    def test_failed_delivery_stops_before_next_notice(self):
        self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("q"),
                               (200, {"events": [message_event(20, 101), message_event(21, 102)]}),
                               (418, {})]
        code, _, err = self.finish(self.launch(BOT, SEND_STATUS="9"))
        self.assertNotEqual(code, 0)
        self.assertIn("delivery", err)
        self.assertNotIn("sender-private-diagnostic", err)
        self.assertEqual(self.calls("agentapi"), [self.notice(101)])

    def test_enrollment_accepts_literal_name_and_inherits_input(self):
        self.server.actions = [(418, {})]
        owner = self.launch("--ponyhelp", READ_INPUT="yes", stdin=subprocess.PIPE)
        out, err = owner.communicate(input="agent input", timeout=8)
        self.assertIn("418", err)
        self.assertEqual(out, "")
        self.assertEqual((self.work / "enroll.input").read_text(), "agent input")
        self.assertEqual(self.calls("zulip-enroll")[0][-1], "--ponyhelp")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux shell helper")
    def test_malformed_packaged_enrollment_fails(self):
        (self.work / "zulip-enroll").write_text('printf "%s\\n" "$PROFILE"\n')
        self.server.actions = [(418, {})]
        code, _, err = self.finish(self.launch(BOT))
        self.assertNotEqual(code, 0)
        self.assertNotIn("Zulip profile:", err)

    def test_existing_flock_excludes_new_daemon(self):
        import fcntl

        directory = self.work / ".cache/zulip-mention-listener"
        directory.mkdir(parents=True)
        with (directory / f"agy-{CONVERSATION}.lock").open("wb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, _, err = self.finish(self.launch(BOT))
            self.assertNotEqual(code, 0)
            self.assertIn("already", err)
            self.assertEqual(self.calls("zulip-enroll"), [])

    def test_lock_ignores_case_and_resume_preserves_session_spelling(self):
        original = CONVERSATION.upper()
        owner = self.launch(BOT, ANTIGRAVITY_CONVERSATION_ID=original, HOLD_ENROLLMENT="1")
        self.wait_file("enrolling")
        _, _, err = self.finish(self.launch(BOT))
        self.assertIn("already", err)
        (self.work / "release").touch()
        self.finish(owner)
        self.finish(self.launch(BOT, ANTIGRAVITY_CONVERSATION_ID=original))
        self.assertEqual(self.calls("zulip-enroll"), [
            ["--session", "antigravity:" + original, "--", BOT],
            ["--session", "antigravity:" + original, "--", BOT]])

    def wait_file(self, name):
        path = self.work / name
        deadline = time.monotonic() + 7
        while not path.exists():
            self.assertLess(time.monotonic(), deadline, f"{name} did not appear")
            time.sleep(0.02)
        return path

    def test_owner_group_death_stops_enrollment_descendants(self):
        owner = self.launch(BOT, HOLD_ENROLLMENT="1", GRANDCHILD="zulip-enroll")
        pid = int(self.wait_file("grandchild").read_text())
        os.killpg(owner.pid, signal.SIGKILL)
        owner.communicate(timeout=6)
        self.wait_for_exit(pid)

    def test_enrollment_closes_descendant_output_after_leader_exits(self):
        self.server.actions = [(418, {})]
        owner = self.launch(BOT, GRANDCHILD="zulip-enroll")
        pid = int(self.wait_file("grandchild").read_text())
        _, _, err = self.finish(owner)
        self.assertIn("418", err)
        self.wait_for_exit(pid)

    def test_delivery_deadline_stops_before_next_notice(self):
        self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("q"),
                               (200, {"events": [message_event(20, 101), message_event(21, 102)]})]
        start = time.monotonic()
        owner = self.launch(BOT, HOLD_SEND="1", GRANDCHILD="agentapi")
        pid = int(self.wait_file("grandchild").read_text())
        _, err = owner.communicate(timeout=26)
        self.assertGreaterEqual(time.monotonic() - start, 20)
        self.assertEqual(owner.returncode, 1)
        self.assertIn("confirm notice delivery", err)
        self.assertEqual(self.calls("agentapi"), [self.notice(101)])
        self.wait_for_exit(pid)

    def test_signals_while_polling(self):
        for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            with self.subTest(sig=sig):
                polling = threading.Event()
                release = threading.Event()

                def blocked_poll():
                    polling.set()
                    release.wait(10)

                self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("q"), blocked_poll]
                owner = self.launch(BOT)
                try:
                    self.assertTrue(polling.wait(6))
                    owner.send_signal(sig)
                    self.assertEqual(owner.wait(timeout=5), 1)
                finally:
                    release.set()

    def test_killed_adapter_stops_a_blocked_sender(self):
        self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("q"),
                               (200, {"events": [message_event()]}), (418, {})]
        owner = self.launch(BOT, HOLD_SEND="1")
        sending = self.work / "sending"
        deadline = time.monotonic() + 5
        while not sending.exists():
            self.assertLess(time.monotonic(), deadline, "The sender did not start")
            time.sleep(0.01)
        self.kill_and_check_helper(owner, int(sending.read_text()))

    def kill_and_check_helper(self, owner, pid):
        owner.kill()
        owner.wait(timeout=5)
        self.wait_for_exit(pid)

    def wait_for_exit(self, pid):
        deadline = time.monotonic() + 4
        while process_running(pid):
            self.assertLess(time.monotonic(), deadline, f"Process {pid} survived the adapter")
            time.sleep(0.05)

    def test_killed_adapter_stops_polling_listener_and_releases_conversation(self):
        polling = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def blocked_poll():
            polling.set()
            release.wait(15)
            return None

        self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("q"), blocked_poll]
        owner = self.launch(BOT)
        self.assertTrue(polling.wait(5), "Listener did not poll")
        owner.kill()
        # The polling listener inherits stderr. EOF means it has released
        # that pipe while the fixture still holds its request open.
        owner.communicate(timeout=5)
        release.set()

        self.server.actions = [(200, {"is_bot": True, "user_id": 21}), self.register("resumed"),
                               (200, {"events": [message_event(message_id=607)]}), (418, {})]
        code, _, err = self.finish(self.launch(BOT))
        self.assertNotEqual(code, 0)
        self.assertIn("418", err)
        self.assertEqual(self.calls("agentapi"), [self.notice(607)])
