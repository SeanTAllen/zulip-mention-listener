import configparser
import http.server
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
import urllib.parse


INSTALLATION = Path(os.environ.get("ZML_TEST_INSTALLATION", Path(__file__).resolve().parents[1]))
EXECUTABLE = INSTALLATION / "bin" / "zulip-mention-listener"
if os.name == "nt":
    EXECUTABLE = EXECUTABLE.with_suffix(".exe")

OPENSSL = shutil.which("openssl") or "openssl"
PERSONAL = '<span data-user-id="21" class="user-mention">@Bot</span>'
GROUP = '<span class="user-group-mention" data-user-group-id="21">@Bots</span>'
TEST_KEY = "fake-secret-for-test"


def transport_env(**settings):
    keys = {"all_proxy", "http_proxy", "https_proxy", "no_proxy", "ssl_cert_file", "ssl_cert_dir"}
    env = {k: v for k, v in os.environ.items() if k.lower() not in keys}
    return {**env, **settings}


def message_event(event_id=20, message_id=631, content=PERSONAL):
    return {
        "id": event_id, "type": "message", "flags": ["mentioned"],
        "message": {"id": message_id, "sender_id": 42, "type": "stream", "content_type": "text/html", "content": content},
    }


def write_profile(path, site, email="test@example.com", key=TEST_KEY, ca=None):
    config = configparser.ConfigParser(interpolation=None)
    config["api"] = {"site": site, "email": email, "key": key}
    if ca:
        config["api"]["cert_bundle"] = str(ca)
    with path.open("w") as out:
        config.write(out)


class _Endpoint(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.respond()

    def respond(self):
        self.server.user_agent = self.headers.get("User-Agent")
        path = urllib.parse.urlsplit(self.path)
        form = path.query or self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        params = dict(urllib.parse.parse_qsl(form))
        self.server.seen.append((self.command, path.path, params, self.headers["Authorization"]))
        if self.command == "GET" and path.path == "/api/v1/server_settings":
            action = 200, {"zulip_feature_level": self.server.feature_level}
        else:
            action = self.server.actions.pop(0) if self.server.actions else (418, {})
        if callable(action):
            action = action()
        if action is None:
            self.close_connection = True
            return
        status, payload = action
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if isinstance(payload, threading.Event):
            self.send_header("Content-Length", "1")
            self.end_headers()
            payload.wait(10)
            return
        if payload is None:
            self.send_header("Content-Length", "128")
            self.end_headers()
            self.wfile.write(b'{"code":')
            self.close_connection = True
            return
        if status == 302:
            self.send_header("Location", self.server.site + "/must-never-arrive")
        self.end_headers()
        if isinstance(payload, dict):
            envelope = {"result": "success", "msg": ""}
            if status >= 400:
                envelope.update(result="error", msg="Fixture request failed", code="BAD_REQUEST")
            payload = json.dumps({**envelope, **payload}).encode()
        self.wfile.write(payload)


def start_server(add_cleanup, tls=None):
    server = http.server.HTTPServer(("127.0.0.1", 0), _Endpoint)
    add_cleanup(server.server_close)
    scheme = "https" if tls else "http"
    server.site = f"{scheme}://localhost:{server.server_port}"
    server.actions = []
    server.feature_level = 370
    server.seen = []
    if tls:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    add_cleanup(server.shutdown)
    return server


class ScriptedZulip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.cert = cls.folder / "cert.pem"
        key = cls.folder / "key.pem"
        subprocess.run([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-days", "1", "-subj", "/CN=localhost",
                        "-addext", "subjectAltName=DNS:localhost", "-keyout", key,
                        "-out", cls.cert], check=True, capture_output=True, timeout=15)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cls.cert, key)

        cls.server = start_server(cls.addClassCleanup, ctx)
        cls.site = cls.server.site

    def unrelated_ca(self):
        other = self.folder / "other-ca.pem"
        subprocess.run([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-keyout", str(self.folder / "other-key.pem"), "-out", str(other),
                        "-subj", "/CN=Other CA"], check=True, capture_output=True, timeout=15)
        return other

    def setUp(self):
        self.server.feature_level = 370
        self.server.actions = []
        self.server.seen = []
        self.path = self.folder / "zuliprc"
        write_profile(self.path, self.site, ca=self.cert)
