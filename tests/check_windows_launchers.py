"""Exercise the native entry points from an extracted Windows release archive."""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import uuid

from scripted_zulip import ScriptedZulip, message_event, write_profile


BIN = Path(os.environ["ZML_TEST_INSTALLATION"]) / "bin"
THREAD = "d22ddf5e-f287-4db3-84a7-a5de1526fd51"


class WindowsLaunchers(ScriptedZulip):
    def test_command_lines(self):
        for name in ("zulip-codex", "zulip-agy"):
            result = subprocess.run([BIN / f"{name}.exe", "--help"], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"usage: {name}", result.stdout)
        invalid = subprocess.run([BIN / "zulip-codex.exe", "resume", "invalid"], capture_output=True, timeout=15)
        self.assertEqual(invalid.returncode, 2)

    def test_profile_preserves_pipeline_input(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            for name in ("claude", "codex"):
                shutil.copy2(BIN / "zulip-codex.exe", home / f"{name}.exe")
                (home / f"{name}.py").write_text(
                    "import json, sys\nprint(json.dumps([sys.argv[1:], sys.stdin.readline().strip()]))\n")
            path = [entry for entry in os.get_exec_path()
                    if not (Path(entry.strip('"')) / "zulip-agy.exe").is_file()]
            env = dict(os.environ, PATH=os.pathsep.join([work, *path]), ZML_BIN=str(BIN))
            script = (". (Join-Path $env:ZML_BIN 'zulip-listener.ps1'); "
                      "'prompt' | claude.exe -p; 'prompt' | claude -p; "
                      "'task' | codex.exe exec -; 'task' | codex exec -; (Get-Command zulip-agy.exe).Source")
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                    env=env, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, check=True, timeout=60)
            native_claude, claude, native_codex, codex, agy = result.stdout.splitlines()
            self.assertEqual(claude, native_claude)
            self.assertIn("prompt", claude)
            self.assertEqual(codex, native_codex)
            self.assertIn("task", codex)
            self.assertTrue(Path(agy).samefile(BIN / "zulip-agy.exe"))

    def test_forced_exit_closes_descendant_pipes(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            launcher = home / "fixture.exe"
            shutil.copy2(BIN / "zulip-codex.exe", launcher)
            (home / "fixture.py").write_text(
                "import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, 'child.py'])\ntime.sleep(25)\n")
            (home / "child.py").write_text(
                "from pathlib import Path\nimport time\nPath('ready').touch()\ntime.sleep(25)\n")
            with subprocess.Popen([launcher], cwd=work, stdout=subprocess.PIPE) as process:
                try:
                    deadline = time.monotonic() + 10
                    while not (home / "ready").exists() and time.monotonic() < deadline:
                        time.sleep(0.05)
                    self.assertTrue((home / "ready").is_file())
                finally:
                    process.kill()
                process.communicate(timeout=5)

    def test_codex_forwards_after_a_burst_of_events(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            shutil.copy2(BIN / "zulip-codex.exe", home / "codex.exe")
            shutil.copy2(Path(__file__).with_name("windows_codex_fixture.py"), home / "codex.py")
            shutil.copy2(Path(__file__).with_name("codex_socket_fixture.py"), home)
            env = dict(os.environ, HOME=work, USERPROFILE=work, FIXTURE_THREAD=THREAD,
                       PATH=work + os.pathsep + os.environ["PATH"])
            self.server.actions = [(200, {"is_bot": True, "user_id": 21}),
                                   (200, {"queue_id": "q", "last_event_id": -1}),
                                   (200, {"events": [message_event()]})]
            with subprocess.Popen([BIN / "zulip-codex.exe"], cwd=work, env=env, stderr=subprocess.PIPE,
                                  text=True) as process:
                try:
                    deadline = time.monotonic() + 12
                    while not (home / "enroll").is_file() and time.monotonic() < deadline and process.poll() is None:
                        time.sleep(0.05)
                    self.assertTrue((home / "enroll").is_file(), "Codex failed to drain thread events")
                    digest = hashlib.sha256(("codex:" + THREAD).encode()).hexdigest()
                    profile = home / ".config/pony-zulip/sessions" / digest / "zuliprc"
                    profile.parent.mkdir(parents=True, exist_ok=True)
                    write_profile(profile, self.site, ca=self.cert)
                    _, diagnostics = process.communicate(timeout=20)
                finally:
                    process.kill()
            self.assertEqual(process.returncode, 23, diagnostics)
            request = json.loads((home / "notice.json").read_text())
            self.assertEqual(request["method"], "thread/queue/add")
            params = request["params"]
            self.assertEqual(params["threadId"], THREAD)
            self.assertEqual(uuid.UUID(params["clientUserMessageId"]).version, 4)
            self.assertEqual(params["input"], [{"type": "text", "text": "Zulip mention: " + self.site +
                                                "/#narrow/id/631", "text_elements": []}])

    def agy_fixture(self, home):
        write_profile(home / "fixture.zuliprc", self.site, ca=self.cert)
        helper = home / ".agents/skills/zulip/zulip-enroll.py"
        helper.parent.mkdir(parents=True)
        helper.write_text(
            "import json, os, sys, time\nfrom pathlib import Path\n"
            "with open('enrollments', 'a') as f: print(json.dumps(sys.argv[1:]), file=f)\n"
            "if os.getenv('LEAVE_CHILD'):\n"
            " import subprocess\n"
            " subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "if os.getenv('READ_INPUT'): Path('input').write_text(sys.stdin.read())\n"
            "if os.getenv('HOLD'): Path('ready').touch(); time.sleep(40)\n"
            "print(Path('fixture.zuliprc').resolve())\n")
        shutil.copy2(BIN / "zulip-codex.exe", home / "agy.exe")
        (home / "agy.py").write_text(
            "import json, os, sys, time\n"
            "with open('deliveries', 'a') as f: print(json.dumps(sys.argv[1:]), file=f)\n"
            "if os.getenv('SLOW_SEND'): time.sleep(40)\n"
            "sys.exit(int(os.getenv('SEND_STATUS', '0')))\n")
        return dict(os.environ, HOME=str(home), USERPROFILE=str(home), PATH=str(home) + os.pathsep + os.environ["PATH"],
                    ANTIGRAVITY_CONVERSATION_ID=THREAD, ANTIGRAVITY_LS_ADDRESS="fixture",
                    ANTIGRAVITY_CSRF_TOKEN="fixture")

    def test_agy_enrolls_and_delivers(self):
        with tempfile.TemporaryDirectory(prefix="Windows bot ") as work:
            home = Path(work)
            env = self.agy_fixture(home)
            self.server.feature_level = 371
            self.server.actions = [(200, {"is_bot": True, "user_id": 21}),
                                   (200, {"queue_id": "q", "events": []}),
                                   (200, {"events": [dict(message_event(message_id=759), flags=[]), message_event(21, 762)]}),
                                   (200, {"messages": [{"id": 700, "sender_id": 21}]})]
            env.pop("USERPROFILE")
            env["HOME"] = str(home / "unrelated")
            env.update(HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):])
            cwd = home / "workspace"
            cwd.mkdir()
            shutil.copy2(home / "fixture.zuliprc", cwd)
            name = '- Windows 雪 "quoted" & bot' + chr(92)
            result = subprocess.run([BIN / "zulip-agy.exe", name], env=dict(env, READ_INPUT="1", SEND_STATUS="7", LEAVE_CHILD="1"),
                                    cwd=cwd, input="enrollment input", capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("confirm notice delivery", result.stderr)
            self.assertEqual((cwd / "input").read_text(), "enrollment input")
            self.assertEqual(json.loads((cwd / "enrollments").read_text()), ["--session", "antigravity:" + THREAD, "--", name])
            self.assertEqual(json.loads((cwd / "deliveries").read_text()),
                             ["agentapi", "send-message", THREAD, "Zulip topic reply: " + self.site + "/#narrow/id/759"])

    def test_agy_forwards_two_notices_in_order(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            env = self.agy_fixture(home)
            self.server.actions = [(200, {"is_bot": True, "user_id": 21}),
                                   (200, {"queue_id": "q", "last_event_id": -1}),
                                   (200, {"events": [message_event(20, 301), message_event(21, 302)]}), (418, {})]
            result = subprocess.run([BIN / "zulip-agy.exe", "A bot"], cwd=work, env=env,
                                    capture_output=True, text=True, timeout=15)
            self.assertIn("HTTP 418", result.stderr)
            calls = [json.loads(line) for line in (home / "deliveries").read_text().splitlines()]
            self.assertEqual(calls, [["agentapi", "send-message", THREAD, f"Zulip mention: {self.site}/#narrow/id/{mid}"]
                                     for mid in (301, 302)])

    def test_agy_timeout_stops_after_first_notice(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            env = self.agy_fixture(home)
            self.server.actions = [(200, {"is_bot": True, "user_id": 21}),
                                   (200, {"queue_id": "q", "last_event_id": -1}),
                                   (200, {"events": [message_event(20, 301), message_event(21, 302)]})]
            start = time.monotonic()
            result = subprocess.run([BIN / "zulip-agy.exe", "-.5"], cwd=home, env=dict(env, SLOW_SEND="1"),
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertGreaterEqual(time.monotonic() - start, 20)
            self.assertIn("confirm notice delivery", result.stderr)
            calls = [json.loads(line) for line in (home / "deliveries").read_text().splitlines()]
            self.assertEqual(calls, [["agentapi", "send-message", THREAD, f"Zulip mention: {self.site}/#narrow/id/301"]])

    def test_agy_help_and_qualified_path(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            env = self.agy_fixture(home)
            start = [BIN / "zulip-agy.exe"]
            for args in (["-h"], ["--help"]):
                result = subprocess.run(start + args, env=env, cwd=work, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0)
                self.assertIn(b"usage: zulip-agy", result.stdout)
            result = subprocess.run(start + ["--he"], env=env, cwd=work, capture_output=True, timeout=12)
            self.assertIn(b"HTTP 418", result.stderr)
            self.assertEqual(json.loads((home / "enrollments").read_text())[-1], "--he")
            qualified = dict(env, HOMEPATH=str(home), HOMEDRIVE=home.drive)
            qualified.pop("USERPROFILE", None)
            result = subprocess.run(start + ["Bot"], env=qualified, cwd=work, capture_output=True, timeout=12)
            self.assertIn(b"HTTP 418", result.stderr)
            missing = dict(env, HOMEDRIVE=home.drive)
            missing.pop("USERPROFILE", None)
            missing.pop("HOMEPATH", None)
            result = subprocess.run(start + ["Bot"], env=missing, cwd=work, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(b"home directory", result.stderr)
            env["PATH"] = str(home)[len(home.drive):] + os.pathsep + str(Path(sys.executable).parent)
            result = subprocess.run(start + ["Bot"], env=env, cwd=work, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(b"agy.exe", result.stderr)

    def test_agy_honors_existing_windows_lock(self):
        import msvcrt

        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            env = self.agy_fixture(home)
            directory = home / ".cache/zulip-mention-listener"
            directory.mkdir(parents=True)
            with (directory / f"agy-{THREAD}.lock").open("a+b") as lock:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                result = subprocess.run([BIN / "zulip-agy.exe", "Bot"], env=env, cwd=work, capture_output=True, timeout=10)
                self.assertIn(b"already", result.stderr)
                self.assertFalse((home / "enrollments").exists())

    def test_agy_ctrl_break_fails_enrollment(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            env = self.agy_fixture(home)
            driver = home / "ctrl_break.py"
            driver.write_text(
                "import os, signal, subprocess, sys, time\nfrom pathlib import Path\n"
                "with subprocess.Popen([sys.argv[1], 'Bot'], creationflags=subprocess.CREATE_NEW_PROCESS_GROUP) as child:\n"
                " try:\n"
                "  deadline = time.monotonic() + 12\n"
                "  while not Path('ready').is_file():\n"
                "   if time.monotonic() >= deadline: raise TimeoutError('Enrollment did not start')\n"
                "   time.sleep(0.05)\n"
                "  os.kill(child.pid, signal.CTRL_BREAK_EVENT)\n"
                "  if child.wait(timeout=8) == 0: raise RuntimeError('Interrupted enrollment reported success')\n"
                " finally: child.kill()\n")
            result = subprocess.run([sys.executable, driver, BIN / "zulip-agy.exe"], env=dict(env, HOLD="1"),
                                    cwd=work, creationflags=subprocess.CREATE_NEW_CONSOLE, capture_output=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_agy_competing_start_and_resume(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            env = self.agy_fixture(home)
            start = [BIN / "zulip-agy.exe", "Same bot"]
            with subprocess.Popen(start, cwd=work, env=dict(env, HOLD="1"), stderr=subprocess.PIPE) as first:
                try:
                    deadline = time.monotonic() + 12
                    while not (home / "ready").exists():
                        self.assertLess(time.monotonic(), deadline, "Enrollment did not start")
                        time.sleep(0.05)
                    duplicate = subprocess.run(start, cwd=work, env=dict(env, ANTIGRAVITY_CONVERSATION_ID=THREAD.upper()),
                                               capture_output=True, timeout=8)
                    self.assertIn(b"already", duplicate.stderr)
                finally:
                    first.kill()
                first.communicate(timeout=6)
            result = subprocess.run(start, cwd=work, env=env, capture_output=True, timeout=15)
            self.assertIn(b"HTTP 418", result.stderr)
            self.assertEqual([json.loads(line) for line in (home / "enrollments").read_text().splitlines()],
                             [["--session", "antigravity:" + THREAD, "--", "Same bot"]] * 2)


if __name__ == "__main__":
    unittest.main()
