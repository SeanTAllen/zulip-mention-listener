import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid


BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
from zulip_windows import native_program  # noqa: E402

sys.path.insert(0, str(BIN / "websockets.zip"))
from websockets.exceptions import WebSocketException  # noqa: E402
from websockets.sync.client import connect  # noqa: E402


class Protocol:
    def __init__(self, socket, resume):
        self.socket = socket
        self.resume = resume
        self.thread = queue.Queue()
        self.replies = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        selected = False
        try:
            for frame in self.socket:
                message = json.loads(frame)
                if "id" in message:
                    if message["id"] in (1, 2) and "method" not in message:
                        self.replies.put(message)
                    continue
                if selected:
                    continue
                params = message.get("params", {})
                thread = params.get("thread", {})
                method = message.get("method")
                if (not self.resume and method == "thread/started"
                        and thread.get("threadSource") == "user" and thread.get("ephemeral") is False):
                    self.thread.put(str(uuid.UUID(thread["id"])))
                    selected = True
                elif (self.resume and method == "thread/status/changed"
                      and params.get("threadId") == self.resume and params["status"]["type"] in ("idle", "active")):
                    self.thread.put(self.resume)
                    selected = True
        except (OSError, WebSocketException, ValueError, TypeError, KeyError):
            pass
        finally:
            self.thread.put(None)
            self.replies.put(None)

    def request(self, number, method, params):
        self.socket.send(json.dumps(dict(id=number, method=method, params=params)))
        deadline = time.monotonic() + 20
        while True:
            reply = self.replies.get(timeout=max(0, deadline - time.monotonic()))
            if reply is None:
                raise RuntimeError("Codex closed the connection")
            if reply["id"] == number:
                if "result" not in reply:
                    raise RuntimeError(f"{method} failed")
                return


def forward(protocol, listener):
    try:
        thread_id = protocol.thread.get()
        if thread_id is None:
            raise RuntimeError("Codex closed before selecting a thread")
        print(f"Listening for Zulip enrollment for Codex thread {thread_id}.", file=sys.stderr, flush=True)
        worker = subprocess.Popen([listener, "--codex", thread_id], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, encoding="utf-8")
        try:
            for line in worker.stdout:
                text = line.rstrip("\r\n")
                if text.startswith(("Zulip mention: https://", "Zulip topic reply: https://")):
                    protocol.request(2, "thread/queue/add", dict(
                        threadId=thread_id, clientUserMessageId=str(uuid.uuid4()),
                        input=[dict(type="text", text=text, text_elements=[])]))
                else:
                    print(text, file=sys.stderr, flush=True)
        finally:
            worker.kill()
            worker.wait()
            worker.stdout.close()
    except Exception as error:
        print(f"Zulip forwarding failed ({type(error).__name__}).", file=sys.stderr, flush=True)
    print("Zulip forwarding stopped. Check Zulip for missed notices.", file=sys.stderr, flush=True)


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
    socket = connect(url, additional_headers={"Authorization": "Bearer "+token}, open_timeout=5, proxy=None)
    protocol = Protocol(socket, str(resume) if resume else None)
    protocol.request(1, "initialize", dict(clientInfo=dict(name="zulip-codex", version="1"),
            capabilities=dict(experimentalApi=True)))
    socket.send('{"method":"initialized"}')
    threading.Thread(target=forward, args=(protocol, listener), daemon=True).start()
    args = [codex, "--remote", url, "--remote-auth-token-env", "ZULIP_CODEX_LOCAL_TOKEN"]
    if resume:
        args += ["resume", str(resume)]
    tui = subprocess.Popen(args, env=dict(os.environ, ZULIP_CODEX_LOCAL_TOKEN=token))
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
