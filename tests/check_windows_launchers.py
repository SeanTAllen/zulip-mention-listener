"""Exercise the native entry points from an extracted Windows release archive."""

import hashlib
import json
import os
import shutil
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
            env = dict(os.environ, PATH=work + os.pathsep + os.environ["PATH"], ZML_BIN=str(BIN))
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
            shutil.copy2(BIN / "zulip-agy.exe", launcher)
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

    def test_agy_enrolls_and_delivers(self):
        with tempfile.TemporaryDirectory(prefix="Windows bot ") as work:
            home = Path(work)
            profile = home / "fixture.zuliprc"
            write_profile(profile, self.site, ca=self.cert)
            helper = home / ".agents/skills/zulip/zulip-enroll.py"
            helper.parent.mkdir(parents=True)
            helper.write_text(
                "import json, sys\nfrom pathlib import Path\n"
                "Path('enrollment.json').write_text(json.dumps(sys.argv[1:]))\n"
                "print(Path('fixture.zuliprc').resolve())\n")
            # The native launcher runs its sibling .py and propagates its exit status.
            shutil.copy2(BIN / "zulip-agy.exe", home / "agy.exe")
            (home / "agy.py").write_text(
                "import json, sys\nfrom pathlib import Path\n"
                "Path('delivery.json').write_text(json.dumps(sys.argv[1:]))\n")
            self.server.actions = [(200, {"is_bot": True, "user_id": 21}),
                                   (200, {"queue_id": "q", "last_event_id": -1}),
                                   (200, {"events": [message_event()]})]
            env = dict(os.environ, HOME=work, USERPROFILE=work, PATH=work + os.pathsep + os.environ["PATH"],
                       ANTIGRAVITY_CONVERSATION_ID=THREAD, ANTIGRAVITY_LS_ADDRESS="fixture",
                       ANTIGRAVITY_CSRF_TOKEN="fixture")
            name = "Windows & Python (fixture)"
            result = subprocess.run([BIN / "zulip-agy.exe", name], env=env, cwd=work,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("HTTP 418", result.stderr)
            self.assertEqual(json.loads((home / "enrollment.json").read_text()),
                             ["--session", "antigravity:" + THREAD, "--", name])
            self.assertEqual(json.loads((home / "delivery.json").read_text()),
                             ["agentapi", "send-message", THREAD, "Zulip mention: " + self.site + "/#narrow/id/631"])


if __name__ == "__main__":
    unittest.main()
