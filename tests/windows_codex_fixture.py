"""Stand in for the native Codex app-server and TUI in the Windows archive test."""

import hashlib
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ["ZML_TEST_INSTALLATION"]) / "bin/websockets.zip"))
from websockets.sync.server import serve  # noqa: E402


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
    assert socket.request.headers["Authorization"] == "Bearer " + token


def serve_observer(socket):
    init = json.loads(socket.recv(timeout=5))
    assert init["method"] == "initialize"
    socket.send(json.dumps({"id": init["id"], "result": {}}))
    assert json.loads(socket.recv(timeout=5))["method"] == "initialized"
    observe(socket)
    thread = {"id": os.environ["FIXTURE_THREAD"], "threadSource": "user", "ephemeral": False}
    socket.send(json.dumps({"method": "thread/started", "params": {"thread": thread}}))
    for _ in range(80):
        socket.send('{"method":"turn/started","params":{}}')
    assert socket.ping().wait(5)
    Path("enroll").touch()
    notice = json.loads(socket.recv(timeout=15))
    Path("notice.json").write_text(json.dumps(notice))
    socket.send(json.dumps({"id": notice["id"], "result": {}}))
    Path("ack").touch()
    socket.wait_closed()


if sys.argv[1] == "app-server":
    with serve(serve_observer, "127.0.0.1", 0) as server:
        port = server.socket.getsockname()[1]
        print(f"ws://127.0.0.1:{port}", flush=True)
        server.serve_forever()
else:
    env_key = sys.argv[sys.argv.index("--remote-auth-token-env") + 1]
    Path("token").write_text(os.environ[env_key])
    wait_for("ack")
    sys.exit(23)
