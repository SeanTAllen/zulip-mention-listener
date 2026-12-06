import argparse
import hashlib
import os
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import threading
import uuid


BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
from zulip_windows import native_program  # noqa: E402

def main():
    parser = argparse.ArgumentParser(prog="zulip-codex")
    sub = parser.add_subparsers()
    sub.add_parser("resume").add_argument("thread", type=uuid.UUID)
    resume = getattr(parser.parse_args(), "thread", None)
    codex = native_program("codex.exe")
    listener = BIN / "zulip-mention-listener.exe"
    if not codex or not listener.is_file():
        parser.error("Install Codex and the Windows listener first.")
    token = secrets.token_urlsafe(32)
    server = subprocess.Popen([codex, "app-server", "--listen", "ws://127.0.0.1:0", "--ws-auth",
            "capability-token", "--ws-token-sha256", hashlib.sha256(token.encode()).hexdigest()],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW)
    endpoints = queue.Queue()

    def read_output():
        found = False
        for line in server.stdout:
            match = re.search(rb"ws://127\.0\.0\.1:[1-9][0-9]*", line)
            if match and not found:
                found = True
                endpoints.put(match[0].decode())
        endpoints.put(None)

    threading.Thread(target=read_output, daemon=True).start()
    try:
        url = endpoints.get(timeout=15)
    except queue.Empty:
        raise RuntimeError("Timed out waiting for the private Codex app-server") from None
    if not url:
        raise RuntimeError("Codex exited before opening its listener. Check that Codex supports --ws-auth capability-token.")
    session_env = dict(os.environ, ZULIP_CODEX_LOCAL_TOKEN=token)
    worker = subprocess.Popen([listener, "--codex-worker", url, str(resume or "")],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, env=session_env,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    with worker.stdout:
        if worker.stdout.readline().strip() != b"ready":
            raise RuntimeError("The listener could not initialize the Codex connection")
    args = [codex, "--remote", url, "--remote-auth-token-env", "ZULIP_CODEX_LOCAL_TOKEN"]
    if resume:
        args += ["resume", str(resume)]
    tui = subprocess.Popen(args, env=session_env)
    while True:
        try:
            return tui.wait()
        except KeyboardInterrupt:
            continue


if __name__ == "__main__":
    try:
        status = main()
    except Exception as error:
        print(f"Could not start zulip-codex: {error}", file=sys.stderr, flush=True)
        status = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)
