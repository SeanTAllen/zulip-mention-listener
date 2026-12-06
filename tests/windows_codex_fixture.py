"""Stand in for the native Codex app-server and TUI in the Windows archive test."""

import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import sys
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_socket_fixture import Observer  # noqa: E402


def log_exception(kind, value, trace):
    with Path("probe.log").open("a", encoding="utf-8") as log:
        traceback.print_exception(kind, value, trace, file=log)
    sys.__excepthook__(kind, value, trace)


if os.getenv("CONSOLE_PROBE"):
    sys.excepthook = log_exception


def wait_for(path):
    deadline = time.monotonic() + 15
    while not Path(path).is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError(path)
        time.sleep(0.05)


def observe(socket):
    wait_for("token")
    if not os.getenv("EOF_ENDPOINT"):
        print("x" * (1024 * 1024), flush=True)
    token = Path("token").read_text()
    assert token != "stale"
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
    socket.send({"method": "thread/status/changed", "params": {"threadId": thread["id"], "status": {"type": "idle"}}})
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
        assert "ZULIP_CODEX_LOCAL_TOKEN" not in os.environ
        # A digit can arrive after the first read of the port.
        url = f"ws://127.0.0.1:{server.getsockname()[1]}"
        Path("url").write_text(url)
        print(url[:-1], file=sys.stderr, end="", flush=True)
        time.sleep(0.1)
        if os.getenv("EOF_ENDPOINT"):
            print(url[-1], file=sys.stderr, end="", flush=True)
            os.close(1)
            os.close(2)
        else:
            print(url[-1], file=sys.stderr, flush=True)
        connection, _ = server.accept()
        connection.settimeout(15)
        observer = Observer(connection)
        if os.getenv("SILENT_OBSERVER"):
            Path("connected").touch()
            time.sleep(60)
        elif os.getenv("SLOW_OBSERVER"):
            time.sleep(13)
        serve_observer(observer)
else:
    assert sys.argv[sys.argv.index("--remote") + 1] == Path("url").read_text()
    assert sys.argv[-2:] == ["resume", os.environ["FIXTURE_THREAD"]]
    if os.getenv("CONSOLE_PROBE"):
        import ctypes
        from ctypes import wintypes
        from windows_console_probe import received_private_handle

        def on_break(signum, frame):
            Path("break").touch()

        signal.signal(signal.SIGBREAK, on_break)
        assert not received_private_handle()
        mode = wintypes.DWORD()
        kernel = ctypes.windll.kernel32
        assert kernel.GetConsoleMode(kernel.GetStdHandle(-11), ctypes.byref(mode))
        assert mode.value == int(os.environ["PROBE_OUTPUT_MODE"])
    env_key = sys.argv[sys.argv.index("--remote-auth-token-env") + 1]
    Path("token").write_text(os.environ[env_key])
    wait_for("break" if os.getenv("CONSOLE_PROBE") else "ack")
    sys.exit(0x12345678)
