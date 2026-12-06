"""Exercise enrollment through a real OpenSSH server in a disposable Linux container."""

import configparser
import hashlib
import json
import os
import pty
import select
import signal
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time


ROOT = Path("/tmp/enrollment-fixture")
HOME = ROOT / "operator %h ${UNSET} home"
ACCOUNT = "enrollment-test"
BROKER = "zulip-enroll"
SITE = "https://fixture.example"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, timeout=20, text=True, **kwargs)


def endpoint():
    key = sys.stdin.readline().strip()
    (ROOT / "broker.key").write_text(key + "\n")
    print(json.dumps({"environment": "wsl", "host": "localhost", "host_key": host_key()}))


def host_key():
    return " ".join((ROOT / "sshd.pub").read_text().split()[:2])


def broker():
    request = json.load(sys.stdin)
    if request == {"operation": "check"}:
        print(json.dumps({"service": "zulip-enrollment", "site": SITE, "environment": "wsl"}))
    else:
        identity = hashlib.sha256(request["capability"].encode()).hexdigest()[:40]
        print(json.dumps({"email": f"agent-{identity}-bot@fixture.example", "site": SITE, "key": "a" * 32}))


def setup_in_terminal():
    pid, terminal = pty.fork()
    if pid == 0:
        os.execvp("runuser", ["runuser", "-u", ACCOUNT, "--", "env", "-u", "HOME", "-u", "DISPLAY",
                              "-u", "SSH_ASKPASS", "-u", "SSH_ASKPASS_REQUIRE",
                              "/listener/bin/zulip-enroll", "setup", ACCOUNT + "@registration"])
    received = bytearray()
    sent = False
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            child, status = os.waitpid(pid, os.WNOHANG)
            if child:
                pid = 0
                if os.waitstatus_to_exitcode(status) or not sent:
                    raise RuntimeError("Setup did not complete through its terminal prompt.")
                return
            if select.select([terminal], [], [], 0.1)[0]:
                try:
                    received.extend(os.read(terminal, 4096))
                except OSError:
                    continue
                if not sent and b"passphrase" in received.lower():
                    os.write(terminal, b"fixture passphrase\n")
                    sent = True
        raise TimeoutError("Setup did not finish on the controlling terminal.")
    finally:
        if pid:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        os.close(terminal)


def check():
    if not Path("/.dockerenv").exists() or os.geteuid() != 0:
        raise RuntimeError("Run this test in a disposable Docker container as root.")
    ROOT.mkdir(mode=0o755)
    command = Path(__file__).resolve()
    for user, home in ((ACCOUNT, HOME), (BROKER, ROOT / "broker")):
        run("useradd", "-m", "-d", home, "-s", "/bin/sh", "-p", "*", user)
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", ROOT / "sshd")
    ssh = HOME / ".ssh"
    ssh.mkdir(mode=0o700)
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "fixture passphrase", "-f", ssh / "operator")
    ask = ROOT / "askpass"
    ask.write_text("#!/bin/sh\nprintf '%s\\n' 'fixture passphrase'\n")
    ask.chmod(0o755)
    (ssh / "config").write_text("Host registration\n  HostName localhost\n  IdentityFile /tmp/enrollment-fixture/operator-key\n  UserKnownHostsFile /tmp/enrollment-fixture/known_hosts\n")
    (ROOT / "known_hosts").write_text("localhost " + host_key() + "\n")
    run("chown", "-R", ACCOUNT, ssh)
    shutil.copy2(ssh / "operator", ROOT / "operator-key")
    run("chown", ACCOUNT, ROOT / "operator-key")
    (ROOT / "operator.key").write_bytes((ssh / "operator.pub").read_bytes())
    key = ROOT / "broker.key"
    key.touch()
    run("chown", ACCOUNT, key)
    config = ROOT / "sshd_config"
    config.write_text(f"""ListenAddress 127.0.0.1
HostKey "{ROOT}/sshd"
PidFile "{ROOT}/pid"
PasswordAuthentication no
KbdInteractiveAuthentication no
StrictModes no
DisableForwarding yes
Match User {ACCOUNT}
    AuthorizedKeysFile "{ROOT}/operator.key"
    ForceCommand {sys.executable} {command} registration
Match User {BROKER}
    AuthorizedKeysFile "{key}"
    ForceCommand {sys.executable} {command} broker
""")
    Path("/run/sshd").mkdir(exist_ok=True)
    with subprocess.Popen([shutil.which("sshd"), "-D", "-e", "-f", config]) as server:
        try:
            deadline = time.monotonic() + 5
            while True:
                try:
                    with socket.create_connection(("127.0.0.1", 22), timeout=1):
                        break
                except OSError:
                    if server.poll() is not None or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)

            def enroll(*args, check=True):
                return subprocess.run(["runuser", "-u", ACCOUNT, "--", "env", "-u", "HOME", "/listener/bin/zulip-enroll", *args],
                                      timeout=20, text=True, capture_output=True, check=check,
                                      env={**os.environ, "SSH_ASKPASS_REQUIRE": "force",
                                           "SSH_ASKPASS": str(ask), "DISPLAY": ":0"})

            result = enroll("setup", ACCOUNT + "@registration", check=False)
            if result.returncode:
                raise RuntimeError(result.stderr)
            setup_in_terminal()
            args = ("--session", "one", "Agent")
            profile = Path(enroll(*args).stdout.strip())
            assert profile.is_relative_to(HOME)
            bot = configparser.ConfigParser()
            bot.read(profile)
            assert bot["api"]["site"] == SITE
            saved = profile.read_bytes()
            route = HOME / ".config/pony-zulip/endpoint.json"
            data = json.loads(route.read_bytes())
            data["host_key"] = " ".join((ssh / "operator.pub").read_text().split()[:2])
            route.write_text(json.dumps(data))
            assert enroll(*args, check=False).returncode != 0
            assert profile.read_bytes() == saved
        finally:
            server.terminate()
            server.wait(timeout=5)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        check()
    elif sys.argv[1] == "registration" and os.environ["SSH_ORIGINAL_COMMAND"] == "pony-zulip-register-environment":
        endpoint()
    elif sys.argv[1] == "broker":
        broker()
    else:
        raise SystemExit(1)
