import base64
import hashlib
import json
import os
import subprocess
import threading

from scripted_zulip import EXECUTABLE, GROUP, PERSONAL, TEST_KEY, ScriptedZulip, message_event, start_server, write_profile


ROTATED_KEY = "fixture-rotated-credential"


class ExecutableContract(ScriptedZulip):
    def listen(self, actions, terminal_status=418):
        self.server.actions.extend(actions + [(terminal_status, {"msg": TEST_KEY})])
        result = subprocess.run([EXECUTABLE, "--profile", self.path], capture_output=True,
                                text=True, timeout=12)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.notices = result.stdout.splitlines()
        output = result.stdout + result.stderr
        for key in (TEST_KEY, ROTATED_KEY):
            self.assertNotIn(key, output)
            token = base64.b64encode(f"test@example.com:{key}".encode()).decode()
            self.assertNotIn(token, output)
        return result.stderr

    def test_harness_identity_errors(self):
        for env, reason in (({}, "session ID"), ({"CLAUDE_CODE_SESSION_ID": "a",
                                                 "CODEX_THREAD_ID": "b"}, "CODEX_THREAD_ID")):
            with self.subTest(env=env):
                result = subprocess.run([EXECUTABLE, "--claude"], env={"PATH": os.environ["PATH"], **env},
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 1)
                self.assertIn(reason, result.stdout)
                self.assertEqual(result.stderr, result.stdout)

    def test_refuse_redirect_and_redact_errors(self):
        self.assertIn("302", self.listen([], terminal_status=302))
        self.assertEqual(self.notices, [])
        expected = "Basic " + base64.b64encode(f"test@example.com:{TEST_KEY}".encode()).decode()
        self.assertEqual(self.server.seen, [("GET", "/api/v1/users/me", {}, expected)])

    def test_shutdown_before_enrollment(self):
        env = {"HOME": str(self.folder), "PATH": os.environ["PATH"], "CLAUDE_CODE_SESSION_ID": "unenrolled"}
        for args in (["--claude"], ["--codex", "unenrolled"]):
            with self.subTest(args=args), subprocess.Popen([EXECUTABLE, *args], env=env,
                                                           stdout=subprocess.PIPE) as process:
                try:
                    with self.assertRaises(subprocess.TimeoutExpired, msg="listener exited before enrollment"):
                        process.wait(1)
                    process.stdout.close()
                    self.assertEqual(process.wait(3), 0)
                finally:
                    process.kill()
        self.assertEqual(self.server.seen, [])

    def test_only_numeric_message_links(self):
        for value in (True, 0, -1, "632\nextra notice"):
            with self.subTest(value=value):
                self.server.actions.clear()
                reason = self.listen([(200, {"result": "success", "is_bot": True, "user_id": 21}),
                                      (200, {"result": "success", "queue_id": "q", "last_event_id": -1}),
                                      (200, {"result": "success", "events": [message_event(message_id=value)]})])
                self.assertIn("numeric ID", reason)
                self.assertEqual(self.notices, [])

    def test_session_profiles_and_shutdown_during_poll(self):
        session = "shared-test-id"
        home = self.folder / "sessions-test"
        for harness in ("claude", "codex"):
            with self.subTest(harness=harness):
                digest = hashlib.sha256(f"{harness}:{session}".encode()).hexdigest()
                profile = home / ".config/pony-zulip/sessions" / digest / "zuliprc"
                profile.parent.mkdir(parents=True)
                entered = threading.Event()
                release = threading.Event()

                def long_poll():
                    entered.set()
                    release.wait(10)
                    return None

                self.server.actions = [
                    (200, {"result": "success", "is_bot": True, "user_id": 21}),
                    (200, {"result": "success", "queue_id": "q", "last_event_id": -1}),
                    long_poll,
                ]
                env = {"HOME": str(home), "PATH": os.environ["PATH"]}
                args = [EXECUTABLE, "--" + harness]
                if harness == "claude":
                    env["CLAUDE_CODE_SESSION_ID"] = session
                else:
                    args.append(session)
                write_profile(profile, self.site, ca=self.cert)
                with subprocess.Popen(args, env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as process:
                    try:
                        self.assertTrue(entered.wait(5), "session did not poll with its profile")
                        process.stdout.close()
                        self.assertEqual(process.wait(3), 0)
                    finally:
                        process.kill()
                        release.set()
                profile.unlink()

    def test_channel_filter_and_notice_format(self):
        contents = [PERSONAL + PERSONAL, GROUP, PERSONAL.replace("21", "210"),
                    PERSONAL.replace("user-mention", "silent user-mention") + GROUP,
                    f"<blockquote>{PERSONAL}</blockquote>", f"<code>{PERSONAL}</code>",
                    "plain text", GROUP + PERSONAL]
        events = [message_event(i, 810 + i, content) for i, content in enumerate(contents)]
        events.append(dict(message_event(len(events), 999), flags=[]))
        self.listen([(200, {"result": "success", "is_bot": True, "user_id": 21}),
                     (200, {"result": "success", "queue_id": "q", "last_event_id": -1}),
                     (200, {"result": "success", "events": events})])
        self.assertEqual(self.notices, [f"Zulip mention: {self.site}/#narrow/id/810",
                                       f"Zulip mention: {self.site}/#narrow/id/817"])

    def test_register_retry_expiry_and_replay(self):
        user = (200, {"result": "success", "is_bot": True, "user_id": 21})
        first = (200, {"result": "success", "queue_id": "queue-one", "last_event_id": 17})
        next_queue = (200, {"result": "success", "queue_id": "queue-two", "last_event_id": -1})
        accepted = message_event()
        filtered = message_event(21, 632, GROUP)
        self.listen([user, first,
                     (200, {"result": "success", "events": [{"id": 18, "type": "heartbeat"},
                                                           accepted, filtered]}),
                     (503, {}), (200, {"result": "success", "events": [accepted, message_event(21, 632)]}),
                     (400, {"code": "BAD_EVENT_QUEUE_ID"}), next_queue,
                     (400, {"code": "BAD_EVENT_QUEUE_ID"}), next_queue,
                     (200, {"result": "success", "events": [message_event(0, 810)]})])
        self.assertEqual(self.notices, [
            f"Zulip mention: {self.site}/#narrow/id/631",
            "Zulip mention listener lost its event queue. Check Zulip for missed mentions.",
            f"Zulip mention: {self.site}/#narrow/id/810",
        ])
        seen = self.server.seen
        self.assertEqual(seen[0][:3], ("GET", "/api/v1/users/me", {}))
        registration = {k: json.loads(v) for k, v in seen[1][2].items()}
        self.assertEqual(registration, {"event_types": ["message"], "fetch_event_types": [],
                                       "apply_markdown": True, "narrow": [["is", "mentioned"]]})
        self.assertEqual([r[:2] for r in seen if r[1].endswith("register")],
                         [("POST", "/api/v1/register")] * 3)
        polls = [(r[2]["queue_id"], r[2]["last_event_id"]) for r in seen if r[1].endswith("events")]
        self.assertEqual(polls, [("queue-one", "17"), ("queue-one", "21"), ("queue-one", "21"),
                                 ("queue-one", "21"), ("queue-two", "-1"), ("queue-two", "-1"),
                                 ("queue-two", "0")])

    def test_separate_queue_losses_report_separate_gaps(self):
        register = (200, {"result": "success", "queue_id": "q", "last_event_id": -1})
        expired = (400, {"code": "BAD_EVENT_QUEUE_ID"})
        self.listen([(200, {"result": "success", "is_bot": True, "user_id": 21}),
                     register, expired, register, (200, {"result": "success", "events": []}),
                     expired, register])
        self.assertEqual(len(self.notices), 2)
        self.assertTrue(all("lost its event queue" in notice for notice in self.notices))

    def test_unusable_responses_stop(self):
        for response, reason in [((200, b"{"), "invalid JSON"),
                                 ((200, {"result": "error"}), "unsuccessful response"),
                                 ((400, {"code": "OTHER"}), "HTTP 400"),
                                 ((418, {"msg": TEST_KEY}), "HTTP 418")]:
            with self.subTest(response=response):
                self.assertIn(reason, self.listen([
                    (200, {"result": "success", "is_bot": True, "user_id": 21}),
                    (200, {"result": "success", "queue_id": "q", "last_event_id": -1}), response]))
                self.server.actions.clear()
                self.assertEqual(self.notices, [])

    def test_refuse_unchanged_or_reassigned_profile(self):
        def reassign():
            write_profile(self.path, self.site, email="other@example.com", key="new", ca=self.cert)
            return 401, {}
        for action, reason in [((401, {}), "Refresh enrollment"), (reassign, "different identity")]:
            with self.subTest(reason=reason):
                self.assertIn(reason, self.listen([action]))
                self.assertEqual(len(self.server.seen), 1)
                self.server.actions.clear()
                self.server.seen.clear()

    def test_interrupted_error_body_retries_same_queue(self):
        self.listen([(200, {"result": "success", "is_bot": True, "user_id": 21}),
                     (200, {"result": "success", "queue_id": "test", "last_event_id": 12}),
                     (400, None), (200, {"result": "success", "events": [message_event()]})])
        polls = [r[2] for r in self.server.seen if r[1].endswith("events")]
        self.assertEqual(polls[:2], [{"queue_id": "test", "last_event_id": "12"}] * 2)
        self.assertEqual(self.notices, [f"Zulip mention: {self.site}/#narrow/id/631"])

    def test_refresh_on_auth_failure_preserves_identity_and_cursor(self):
        def replace_key():
            write_profile(self.path, self.site, key=ROTATED_KEY, ca=self.cert)
            return 401, {}
        self.listen([(200, {"result": "success", "is_bot": True, "user_id": 21}),
                     (200, {"result": "success", "queue_id": "old", "last_event_id": 4}),
                     (200, {"result": "success", "events": [{"id": 8, "type": "heartbeat"}]}),
                     replace_key, (200, {"result": "success", "is_bot": True, "user_id": 21}),
                     (200, {"result": "success", "events": [message_event()]})])
        requests = self.server.seen
        self.assertEqual(requests[3][2], {"queue_id": "old", "last_event_id": "8"})
        self.assertEqual(requests[3][2], requests[5][2])
        header = "Basic " + base64.b64encode(f"test@example.com:{ROTATED_KEY}".encode()).decode()
        self.assertEqual(requests[4][1:], ("/api/v1/users/me", {}, header))
        self.assertEqual(requests[5][3], header)
        self.assertEqual(self.notices, [f"Zulip mention: {self.site}/#narrow/id/631"])

    def test_refuse_rotated_identity(self):
        def replace_user():
            write_profile(self.path, self.site, key=ROTATED_KEY, ca=self.cert)
            return 401, {}
        reason = self.listen([(200, {"result": "success", "is_bot": True, "user_id": 21}),
                              (200, {"result": "success", "queue_id": "old", "last_event_id": 4}),
                              replace_user, (200, {"result": "success", "is_bot": True, "user_id": 22})])
        self.assertIn("another user", reason)
        self.assertEqual(self.notices, [])
        self.assertEqual(len(self.server.seen), 4)

    def test_human_profile_does_not_register(self):
        reason = self.listen([(200, {"result": "success", "is_bot": False, "user_id": 21})])
        self.assertIn("session bot", reason)
        self.assertEqual(len(self.server.seen), 1)

    def test_refuse_plaintext_before_sending_credentials(self):
        plaintext = start_server(self.addCleanup)
        write_profile(self.path, plaintext.site)
        self.assertIn("HTTPS", self.listen([]))
        self.assertEqual(plaintext.seen, [])
        self.assertEqual(self.notices, [])

    def test_untrusted_certificate(self):
        write_profile(self.path, self.site)
        self.assertIn("certificate verification", self.listen([]))
        self.assertEqual(self.server.seen, [])
