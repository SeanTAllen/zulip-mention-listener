import contextlib
import io
import socket
import tempfile
import unittest
from pathlib import Path

import listener
from scripted_zulip import GROUP, PERSONAL, TEST_KEY, ScriptedZulip, message_event, write_profile


class Mentions(unittest.TestCase):
    def test_personal_mention(self):
        for content in (PERSONAL, PERSONAL * 2, GROUP + PERSONAL, "<blockquote>Joe</blockquote>" + PERSONAL):
            with self.subTest(content=content):
                self.assertEqual(listener._notice(message_event(content=content), 21, "https://realm"),
                                 "Zulip mention: https://realm/#narrow/id/631")

    def test_rejected_candidates(self):
        for content in (GROUP, PERSONAL.replace("21", "210"), PERSONAL.replace("21", "*"),
                        PERSONAL.replace("user-mention", "silent user-mention") + GROUP,
                        PERSONAL.replace("user-mention", "other-user-mention"),
                        GROUP + f"<blockquote><p>{PERSONAL}</p></blockquote>",
                        f"<pre><code>{PERSONAL}</code></pre>", "@Bot", "&lt;span&gt;"):
            with self.subTest(content=content):
                self.assertIsNone(listener._notice(message_event(content=content), 21, "https://realm"))
        self.assertIsNone(listener._notice(dict(message_event(), flags=[]), 21, "https://realm"))
        self.assertIsNone(listener._notice({"type": "heartbeat"}, 21, "https://realm"))
        with self.assertRaises(listener.ListenerError):
            listener._notice(dict(message_event(), flags="unmentioned"), 21, "https://realm")


class ProfileTests(unittest.TestCase):
    def test_only_https_origins(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "zuliprc"
            for site in ("http://localhost", "https://one@two", "https://one/route",
                         "https://one?q=1", "https://one#anchor", "https://one:65536",
                         "https://a..b", "https://" + "a" * 64 + ".example"):
                with self.subTest(site=site), self.assertRaises(listener.ListenerError):
                    write_profile(path, site)
                    listener._Profile.load(path)
            write_profile(path, "https://realm.example:8765/")
            self.assertEqual(listener._Profile.load(path).site, "https://realm.example:8765")


class ConnectionTests(ScriptedZulip):
    def setUp(self):
        super().setUp()
        self.notices = []
        self.delays = []

    def listen(self, actions, terminal_status=418):
        def record_delay(delay):
            if len(self.delays) >= len(actions) + 1:
                self.fail("Listener kept retrying after the scripted responses ended")
            self.delays.append(delay)

        self.server.actions.extend(actions + [(terminal_status, {"msg": TEST_KEY})])
        with contextlib.redirect_stderr(io.StringIO()) as log, self.assertRaises(listener.ListenerError) as err:
            listener._listen(self.path, self.notices.append, record_delay)
        self.assertNotIn(TEST_KEY, str(err.exception) + log.getvalue() + "".join(self.notices))
        return str(err.exception)

    def test_backoff_and_rate_limit(self):
        self.listen([(200, {"result": "success", "is_bot": True, "user_id": 21}),
                     (200, {"result": "success", "queue_id": "q", "last_event_id": 9}),
                     (429, {"retry-after": 41.25}), (408, {}), (429, {})] + [(503, {})] * 4)
        self.assertEqual(self.delays, [41.25, 2, 4, 8, 16, 30, 30])
        polls = [r[2] for r in self.server.seen if r[1].endswith("events")]
        self.assertEqual(polls, [{"queue_id": "q", "last_event_id": "9"}] * 8)

    def test_backoff_only_for_consecutive_expirations(self):
        user = (200, {"result": "success", "is_bot": True, "user_id": 21})
        register = (200, {"result": "success", "queue_id": "q", "last_event_id": -1})
        expired = (400, {"code": "BAD_EVENT_QUEUE_ID"})
        polled = (200, {"result": "success", "events": []})
        self.listen([user, register, expired, register, expired, register, expired,
                     register, polled, expired, register, expired, register])
        self.assertEqual(self.delays, [1, 2, 1])

    def test_refused_connection_retries(self):
        class StopAfterRetry(Exception):
            pass

        def stop(delay):
            self.assertEqual(delay, 1)
            raise StopAfterRetry

        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            write_profile(self.path, f"https://localhost:{closed.getsockname()[1]}", ca=self.cert)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(StopAfterRetry):
                listener._listen(self.path, self.notices.append, stop)
