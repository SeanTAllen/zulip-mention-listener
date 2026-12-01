import base64
import configparser
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from scripted_zulip import EXECUTABLE, ScriptedZulip


class Enrollment(ScriptedZulip):
    def test_profiles_returned_by_the_installed_helper(self):
        helper = shutil.which("zulip-enroll")
        if helper is None:
            self.skipTest("zulip-enroll is not installed")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            prefix = home / ".config/pony-zulip"
            prefix.mkdir(parents=True)
            key = b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + bytes(32)
            site = "https://fixture.example"
            (prefix / "endpoint.json").write_text(json.dumps({
                "site": site, "host": "broker.invalid", "environment": "wsl",
                "host_key": "ssh-ed25519 " + base64.b64encode(key).decode(),
            }))
            reply = home / "reply.json"
            reply.write_text(json.dumps({"site": site, "email": "agent-" + "1" * 40 + "-bot@fixture.example",
                                         "key": "a" * 32}))
            ssh = home / "ssh"
            ssh.write_text('#!/bin/sh\ncat "$HOME/reply.json"\n')
            ssh.chmod(0o700)
            env = {"HOME": directory, "PATH": directory + os.pathsep + os.defpath}
            for harness, variable in (("claude", "CLAUDE_CODE_SESSION_ID"), ("codex", "CODEX_THREAD_ID")):
                with self.subTest(harness=harness):
                    result = subprocess.run([sys.executable, helper, "Fixture bot"], env={**env, variable: "same-id"},
                                            capture_output=True, text=True, timeout=10, check=True)
                    actual = Path(result.stdout.strip())
                    profile = configparser.ConfigParser(interpolation=None)
                    profile.read(actual)
                    self.assertEqual(profile["api"]["site"], site)
                    contents = actual.read_bytes()
                    self.assertEqual(contents.count(site.encode()), 1)
                    actual.write_bytes(contents.replace(site.encode(), self.site.encode(), 1))
                    email = "agent-" + "1" * 40 + "-bot@fixture.example"
                    auth = "Basic " + base64.b64encode(f"{email}:{'a' * 32}".encode()).decode()
                    args = ["--claude"] if harness == "claude" else ["--codex", "same-id"]
                    child = subprocess.run([EXECUTABLE, *args], env={**env, variable: "same-id", "SSL_CERT_FILE": str(self.cert)},
                                           capture_output=True, text=True, timeout=5)
                    self.assertEqual(child.returncode, 1)
                    self.assertIn("HTTP 418", child.stdout)
                    self.assertEqual(self.server.seen, [("GET", "/api/v1/users/me", {}, auth)])
                    self.server.seen.clear()
