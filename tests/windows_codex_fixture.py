"""Stand in for the native Codex app-server and TUI in the Windows archive test."""

import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_socket_fixture import Observer  # noqa: E402


def wait_for(path):
    deadline = time.monotonic() + 15
    while not Path(path).is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError(path)
        time.sleep(0.05)


def observe(socket):
    wait_for("token")
    token = Path("token").read_text()
    assert hashlib.sha256(token.encode()).hexdigest() == sys.argv[sys.argv.index("--ws-token-sha256") + 1]
    assert socket.headers["Authorization"] == "Bearer " + token


def serve_observer(socket):
    init = socket.request()
    assert init["method"] == "initialize"
    socket.send({"id": init["id"], "result": {}})
    assert socket.request()["method"] == "initialized"
    observe(socket)
    thread = {"id": os.environ["FIXTURE_THREAD"], "threadSource": "user", "ephemeral": False}
    socket.send({"method": "thread/started", "params": {"thread": thread}})
    for _ in range(80):
        socket.send({"method": "turn/started", "params": {}})
    socket.frame(0x89, b"probe")
    assert socket.receive() == (0x8a, b"probe")
    Path("enroll").touch()
    notice = socket.request()
    Path("notice.json").write_text(json.dumps(notice))
    socket.send({"id": notice["id"], "result": {}})
    Path("ack").touch()
    while True:
        time.sleep(1)


if sys.argv[1] == "app-server":
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        print(f"ws://127.0.0.1:{server.getsockname()[1]}", flush=True)
        connection, _ = server.accept()
        connection.settimeout(15)
        serve_observer(Observer(connection))
else:
    env_key = sys.argv[sys.argv.index("--remote-auth-token-env") + 1]
    Path("token").write_text(os.environ[env_key])
    wait_for("ack")
    sys.exit(23)
