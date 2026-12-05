import json
import os
from pathlib import Path
import signal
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

name = Path(sys.argv[0]).name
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

    def launch(self, *args, **env):
        child = subprocess.Popen(
            [ADAPTER, *args], cwd=self.work, env={**self.env, **env},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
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
                               (200, {"events": [event]}), (200, {"messages": [{"id": 700, "sender_id": 21}]}), (418, {})]
        code, _, err = self.finish(self.launch(BOT))
        self.assertIn("418", err)
        self.assertEqual(self.calls("agentapi"), [
            ["send-message", CONVERSATION, f"Zulip topic reply: {self.site}/#narrow/id/759"]])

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

        self.server.actions = [(418, {})]
        code, _, err = self.finish(self.launch(BOT))
        self.assertNotEqual(code, 0)
        self.assertIn("418", err)
        self.assertEqual(len(self.calls("zulip-enroll")), 2)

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

    @unittest.skipUnless(sys.platform == "darwin", "requires kqueue")
    def test_darwin_helper_propagates_exit_with_stderr_closed(self):
        helper = ADAPTER.with_name("zulip-darwin.py")
        result = subprocess.run(["/bin/sh", "-c", 'exec 2>&-; exec "$@"', "sh",
                                 sys.executable, helper, "run", str(os.getpid()), "0",
                                 "/bin/sh", "-c", "sleep 0.2; exit 23"], timeout=5)
        self.assertEqual(result.returncode, 23)

    @unittest.skipUnless(sys.platform == "darwin", "requires kqueue")
    def test_darwin_timeout_kills_unresponsive_sender(self):
        helper = ADAPTER.with_name("zulip-darwin.py")
        sender = ("import os, signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                  "print(os.getpid(), flush=True); signal.pause()")
        with subprocess.Popen([sys.executable, helper, "run", str(os.getpid()), "1",
                               sys.executable, "-c", sender], stdout=subprocess.PIPE, text=True) as child:
            try:
                output, _ = child.communicate(timeout=8)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=6)
        self.assertNotEqual(child.returncode, 0)
        self.assertFalse(process_running(int(output)))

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
