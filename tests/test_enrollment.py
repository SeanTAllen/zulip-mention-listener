import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import listener


class Enrollment(unittest.TestCase):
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
                    with mock.patch.dict(os.environ, {"HOME": directory}):
                        self.assertEqual(listener._session_profile(harness, "same-id"), actual)
                    self.assertEqual(listener._Profile.load(actual).site, site)
