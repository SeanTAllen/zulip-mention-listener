import base64
import configparser
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from scripted_zulip import EXECUTABLE, ScriptedZulip


COMMAND = EXECUTABLE.with_name("zulip-enroll" + (".exe" if os.name == "nt" else ""))
LEGACY = os.environ.get("ZML_LEGACY_ENROLL")
SSH = Path(__file__).with_name("enrollment_ssh.py")


def assert_success(case, result, home):
    if result.returncode and os.name == "nt":
        paths = (".", ".config", ".config/pony-zulip", ".config/pony-zulip/setup.lock",
                 ".config/pony-zulip/enrollment-key")
        for relative in paths:
            path = home / relative
            if path.exists():
                stat = path.lstat()
                acl = subprocess.run(["icacls", path], capture_output=True, text=True, timeout=15)
                print(f"{relative}: attributes={stat.st_file_attributes:x} {acl.stdout}", file=sys.stderr)
    case.assertEqual(result.returncode, 0, result.stderr)


def environment(home):
    if os.name == "nt":
        identity = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], text=True)
        sid = next(csv.reader(identity.splitlines()))[1]
        subprocess.run(["icacls", home, "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
                       capture_output=True, check=True, timeout=10)
        fixture = Path(__file__).resolve().parents[1] / "build/fixture.exe"
        shutil.copy2(fixture, home / "ssh.exe")
        shutil.copy2(SSH, home / "ssh.py")
    else:
        ssh = home / "ssh"
        ssh.write_bytes(f"#!{sys.executable}\n".encode() + SSH.read_bytes())
        ssh.chmod(0o700)
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home),
           "PYTHONIOENCODING": "utf-8", "FIXTURE_HOME": str(home), "PATH": str(home) + os.pathsep + os.environ["PATH"]}
    for key in ("CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID"):
        env.pop(key, None)
    return env


class NativeEnrollment(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="enroll λ ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.prefix = self.home / ".config/pony-zulip"
        self.env = environment(self.home)

    def invoke(self, *args, check=True, **env):
        return subprocess.run([COMMAND, *args], cwd=self.home, env={**self.env, **env},
                              capture_output=True, encoding="utf-8", check=check, timeout=15)

    def test_setup_retry_and_resume(self):
        endpoint = self.prefix / "endpoint.json"
        reject = self.home / "reject"
        reject.touch()
        failed = self.invoke("setup", "operator@office", check=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn("fixture-private-marker", failed.stderr + failed.stdout)
        self.assertFalse(endpoint.exists())
        key = self.prefix / "enrollment-key"
        saved = key.read_bytes()
        reject.unlink()
        self.invoke("setup", "operator@office")
        self.assertEqual(key.read_bytes(), saved)
        route = json.loads(endpoint.read_bytes())
        self.assertEqual(route["enrollment_key"], (self.home / "registered").read_text())
        args = [json.loads(line) for line in (self.home / "ssh-args").read_text().splitlines()]
        self.assertEqual(args[0][-4:], ["-l", "operator", "office", "pony-zulip-register-environment"])
        broker = args[-1]
        self.assertEqual(broker[-1], "zulip-enroll@broker.invalid")
        self.assertIn("StrictHostKeyChecking=yes", broker)
        self.assertIn("IdentityAgent=none", broker)
        self.assertEqual(self.prefix / broker[broker.index("-i") + 1], key)
        result = self.invoke("--session", "session", "--", "--ponyfixture", CODEX_THREAD_ID="ignored")
        profile = self.prefix / "sessions" / hashlib.sha256(b"explicit:session").hexdigest() / "zuliprc"
        self.assertEqual([Path(line).resolve() for line in result.stdout.splitlines()], [profile.resolve()])
        body = json.loads((self.home / "request").read_bytes())
        self.assertEqual(body["name"], "--ponyfixture")
        self.assertEqual(body["target"], {"site": route["site"], "environment": route["environment"]})
        cap = (profile.parent / "capability").read_text()
        self.assertEqual(body["capability"], cap)
        before = profile.read_bytes()
        profile.write_bytes(before.replace(b"key=" + b"a" * 32, b""))
        self.invoke("--session=session", "Renamed")
        self.assertEqual(profile.read_bytes(), before)
        self.assertIn("expected_email", json.loads((self.home / "request").read_bytes()))
        previous = configparser.ConfigParser()
        previous.read(profile)
        for change in ({"email": "agent-" + "0" * 40 + "-bot@fixture.example"}, {"site": "https://another.site"}):
            (self.home / "reply.json").write_text(json.dumps({**dict(previous["api"]), **change}))
            self.assertNotEqual(self.invoke("--session=session", "Renamed", check=False).returncode, 0)
            self.assertEqual(profile.read_bytes(), before)
        if os.name != "nt":
            self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
            self.assertEqual(profile.parent.stat().st_mode & 0o777, 0o700)

    def test_original_identity_survives_failures(self):
        self.invoke("setup")
        args = json.loads((self.home / "ssh-args").read_text().splitlines()[0])
        self.assertEqual(args[-4:], ["-l", "sean", "pony-services", "pony-zulip-register-environment"])
        profile = Path(self.invoke("--session", "retained", "Agent").stdout.strip())
        saved = profile.read_bytes()
        cap = profile.with_name("capability")
        capability = cap.read_bytes()
        cap.unlink()
        for damaged in (None, b"invalid"):
            if damaged is not None:
                cap.write_bytes(damaged)
            self.assertNotEqual(self.invoke("--session", "retained", "Agent", check=False).returncode, 0)
            self.assertEqual(profile.read_bytes(), saved)
            self.assertEqual(cap.read_bytes() if cap.exists() else None, damaged)
        cap.write_bytes(capability)
        endpoint = self.prefix / "endpoint.json"
        original = endpoint.read_bytes()
        key = self.prefix / "enrollment-key"
        key.unlink()
        failed = self.invoke("setup", check=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse(key.exists())
        self.assertEqual(endpoint.read_bytes(), original)

    def test_rejects_untrusted_state_directory(self):
        self.prefix.mkdir(parents=True)
        if os.name == "nt":
            subprocess.run(["icacls", self.prefix, "/grant", "*S-1-1-0:(M)"], check=True, capture_output=True)
        else:
            self.prefix.chmod(0o777)
        result = self.invoke("setup", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.prefix / "enrollment-key").exists())
        self.assertFalse((self.home / "ssh-args").exists())

    def test_bounded_reply_and_retry(self):
        self.invoke("setup")
        reply = self.home / "reply.json"
        args = ("--session", "-42", "Agent")
        profile = Path(self.invoke(*args).stdout.strip())
        saved = configparser.ConfigParser()
        saved.read(profile)
        good = json.dumps(dict(saved["api"])).encode().ljust(65536, b" ")
        reply.write_bytes(good)
        self.assertEqual(Path(self.invoke(*args).stdout.strip()), profile)
        reply.write_bytes(good + b" ")
        self.assertNotEqual(self.invoke(*args, check=False).returncode, 0)
        request = json.loads((self.home / "request").read_bytes())
        reply.unlink()
        self.assertEqual(Path(self.invoke(*args).stdout.strip()), profile)
        self.assertEqual(profile.with_name("capability").read_text(), request["capability"])

    def test_shared_secret_requires_private_permissions(self):
        self.invoke("setup", "")
        args = ("--session", "perms", "Agent")
        profile = Path(self.invoke(*args).stdout.strip())
        cap = profile.with_name("capability")
        if os.name == "nt":
            subprocess.run(["icacls", cap, "/grant", "*S-1-1-0:(R)"], check=True, capture_output=True)
        elif sys.platform == "darwin":
            subprocess.run(["chmod", "+a", "everyone allow read", cap], check=True, capture_output=True)
            self.assertEqual(cap.stat().st_mode & 0o777, 0o600)
        else:
            cap.chmod(0o644)
        self.assertNotEqual(self.invoke(*args, check=False).returncode, 0)

    @unittest.skipIf(os.name == "nt", "Unix configuration symlink")
    def test_configuration_symlink(self):
        target = self.home / "private config"
        target.mkdir(mode=0o700)
        (self.home / ".config").symlink_to(target)
        self.invoke("setup")
        self.assertTrue((target / "pony-zulip/endpoint.json").is_file())
        shared = self.home / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        moved = shared / "config"
        target.rename(moved)
        config = self.home / ".config"
        config.unlink()
        config.symlink_to(moved)
        self.assertNotEqual(self.invoke("setup", check=False).returncode, 0)

    def test_supervisor_reaps_command_at_deadline(self):
        marker = self.home / "ready"
        code = ("import signal, sys, time; from pathlib import Path; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "Path(sys.argv[1]).write_text(str(__import__('os').getpid())); time.sleep(30)")
        result = subprocess.run([EXECUTABLE, "--enroll-child", str(os.getpid()), "2000", "batch",
                                 "arg=" + sys.executable, "arg=-c", "arg=" + code, "arg=" + str(marker)],
                                timeout=10, capture_output=True)
        self.assertTrue(marker.exists(), result.stderr)
        self.assertEqual(result.returncode, 124)
        if os.name != "nt":
            with self.assertRaises(ProcessLookupError):
                os.kill(int(marker.read_text()), 0)

    @unittest.skipUnless(sys.platform == "darwin", "macOS inherited permissions")
    def test_rejects_inherited_read_access_before_key_creation(self):
        self.prefix.mkdir(parents=True)
        subprocess.run(["chmod", "+a", "everyone allow read,file_inherit,directory_inherit", self.prefix],
                       check=True, capture_output=True)
        result = self.invoke("setup", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.prefix / "enrollment-key").exists())

    def test_packaged_antigravity_enrollment(self):
        if os.name == "nt":
            shutil.copyfile(self.home / "ssh.exe", self.home / "agy.exe")
        else:
            api = self.home / "agentapi"
            api.write_text("#!/bin/sh\nexit 1\n")
            api.chmod(0o700)
        self.invoke("setup")
        cid = "c941def1-1432-4419-87c1-2d807943aeab"
        args = [COMMAND.with_name("zulip-agy" + COMMAND.suffix), "Fixture"]
        env = {**self.env, "ANTIGRAVITY_CONVERSATION_ID": cid, "ANTIGRAVITY_LS_ADDRESS": "fixture",
               "ANTIGRAVITY_CSRF_TOKEN": "fixture"}
        reject = self.home / "reject"
        reject.touch()
        result = subprocess.run(args, env=env, cwd=self.home, capture_output=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b"Zulip profile:", result.stderr)
        reject.unlink()
        digest = hashlib.sha256(f"explicit:antigravity:{cid}".encode()).hexdigest()
        profile = self.prefix / "sessions" / digest / "zuliprc"
        with (self.home / "agy.log").open("wb") as log:
            with subprocess.Popen(args, env=env, cwd=self.home, stdout=subprocess.DEVNULL, stderr=log) as daemon:
                try:
                    deadline = time.monotonic() + 20
                    while True:
                        with open(self.home / "agy.log", "rb") as stream:
                            err = stream.read()
                        if b"Zulip profile: " in err and err.endswith(b"\n"):
                            break
                        self.assertIsNone(daemon.poll(), err)
                        self.assertLess(time.monotonic(), deadline, err)
                        time.sleep(0.05)
                finally:
                    daemon.terminate()
                    daemon.wait(timeout=10)
            log.flush()
            err = (self.home / "agy.log").read_bytes()
        paths = [line.removeprefix("Zulip profile: ") for line in err.decode().splitlines()
                 if line.startswith("Zulip profile: ")]
        self.assertTrue(profile.is_file())
        self.assertEqual([Path(line).resolve() for line in paths], [profile.resolve()])

    @unittest.skipIf(os.name == "nt", "Unix process groups")
    def test_stopping_antigravity_stops_packaged_enrollment(self):
        self.invoke("setup")
        api = self.home / "agentapi"
        api.write_text("#!/bin/sh\nexit 1\n")
        api.chmod(0o700)
        env = {**self.env, "ANTIGRAVITY_CONVERSATION_ID": "c941def1-1432-4419-87c1-2d807943aeab",
               "ANTIGRAVITY_LS_ADDRESS": "fixture", "ANTIGRAVITY_CSRF_TOKEN": "fixture", "HOLD_REQUEST": "1"}
        with subprocess.Popen([COMMAND.with_name("zulip-agy"), "Fixture"], cwd=self.home, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as daemon:
            try:
                deadline = time.monotonic() + 15
                marker = self.home / "holding"
                while not marker.exists() or not marker.stat().st_size:
                    self.assertIsNone(daemon.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                ssh = int(marker.read_text())
                daemon.kill()
                daemon.wait(timeout=5)
                deadline = time.monotonic() + 6
                while True:
                    try:
                        os.kill(ssh, 0)
                    except ProcessLookupError:
                        break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
            finally:
                (self.home / "release").touch()
                if daemon.poll() is None:
                    daemon.kill()

    @unittest.skipUnless(os.name == "nt", "Windows account paths")
    def test_windows_account_root_and_private_acl(self):
        env = self.env.copy()
        env.pop("USERPROFILE")
        env.update(HOMEDRIVE=self.home.drive, HOMEPATH=str(self.home)[len(self.home.drive):],
                   HOME=str(self.home / "other"))
        result = subprocess.run([COMMAND, "setup"], env=env, cwd=self.home, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = self.prefix / "enrollment-key"
        script = ("$acl = Get-Acl -LiteralPath $env:FIXTURE_KEY; "
                  "$user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
                  "$acl.Access | ForEach-Object { $_.IdentityReference.Translate("
                  "[Security.Principal.SecurityIdentifier]).Value }; $user")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script],
                                env={**env, "FIXTURE_KEY": str(path)}, capture_output=True, text=True,
                                check=True, timeout=60)
        *trustees, user = result.stdout.splitlines()
        self.assertIn(user, trustees)
        self.assertTrue(set(trustees) <= {user, "S-1-5-18", "S-1-5-32-544"})
        self.assertFalse((self.home / "other" / ".config").exists())

    @unittest.skipUnless(LEGACY, "set ZML_LEGACY_ENROLL to test a mixed installation")
    def test_mixed_installation(self):
        legacy = [sys.executable, LEGACY]
        native = [COMMAND]

        def run(client, *args):
            result = subprocess.run([*client, *args], cwd=self.home, env=self.env, capture_output=True,
                                    encoding="utf-8", timeout=15)
            assert_success(self, result, self.home)
            return result

        run(legacy, "setup")
        key = (self.prefix / "enrollment-key").read_bytes()
        run(native, "setup")
        self.assertEqual((self.prefix / "enrollment-key").read_bytes(), key)
        run(legacy, "setup")
        for first, second, session in ((legacy, native, "old-first"), (native, legacy, "new-first")):
            args = ("--session", session, "Example")
            with self.subTest(session=session):
                profile = Path(run(first, *args).stdout.strip())
                cap = profile.with_name("capability").read_bytes()
                profile.write_bytes(profile.read_bytes().replace(b"key=" + b"a" * 32, b""))
                self.assertEqual(Path(run(second, *args).stdout.strip()).resolve(), profile.resolve())
                self.assertIn(b"key=" + b"a" * 32, profile.read_bytes())
                request = json.loads((self.home / "request").read_bytes())
                self.assertEqual(request["capability"].encode(), cap)
                self.assertIn("expected_email", request)
                self.check_lock(first, second, args)
                self.assertEqual(profile.with_name("capability").read_bytes(), cap)
        for first, second in ((legacy, native), (native, legacy)):
            self.check_lock(first, second, ("setup",))

    def check_lock(self, first, second, args):
        holding = self.home / "holding"
        release = self.home / "release"
        with subprocess.Popen([*first, *args], cwd=self.home, env={**self.env, "HOLD_REQUEST": "1"},
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as holder:
            try:
                deadline = time.monotonic() + 10
                while not holding.exists():
                    self.assertIsNone(holder.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                with subprocess.Popen([*second, *args], cwd=self.home, env=self.env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as waiter:
                    try:
                        subprocess.run([*second, "--session", "independent", "Other"], env=self.env,
                                       cwd=self.home, capture_output=True, check=True, timeout=15)
                        self.assertIsNone(waiter.poll())
                    finally:
                        release.touch()
                        waiter.communicate(timeout=15)
                self.assertEqual(waiter.returncode, 0)
            finally:
                release.touch()
                holder.communicate(timeout=15)
        self.assertEqual(holder.returncode, 0)
        holding.unlink()
        release.unlink()


class Enrollment(ScriptedZulip):
    def test_profiles_authenticate_the_listener(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = environment(home)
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
            (prefix / "enrollment-key").write_text("fixture")
            (prefix / "enrollment-key").chmod(0o600)
            if os.name == "nt":
                env.update(HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):])
                env.pop("USERPROFILE")
            for harness, variable in (("claude", "CLAUDE_CODE_SESSION_ID"), ("codex", "CODEX_THREAD_ID")):
                with self.subTest(harness=harness):
                    if os.name == "nt":
                        if harness == "claude":
                            env["HOME"] = str(home / "separate-shell-home")
                        else:
                            env.pop("HOME", None)
                    result = subprocess.run([COMMAND, "Fixture bot"], env={**env, variable: "same-id"},
                                            capture_output=True, encoding="utf-8", timeout=10)
                    assert_success(self, result, home)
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
