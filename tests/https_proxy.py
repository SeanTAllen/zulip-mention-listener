import http.server
import select
import socket
import threading


def connect_proxy(cleanup, origin_port, *, target_port=None):
    target = f"localhost:{target_port or origin_port}"
    requests = []

    class Proxy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_CONNECT(self):
            requests.append((self.path, self.headers.get("Authorization")))
            if self.path != target:
                self.send_error(403)
                return
            with socket.create_connection(("127.0.0.1", origin_port), timeout=8) as origin:
                self.send_response_only(200)
                self.end_headers()
                peers = {origin: self.connection, self.connection: origin}
                while True:
                    ready, _, _ = select.select(list(peers), [], [], 8)
                    if not ready:
                        return
                    for source in ready:
                        data = source.recv(65536)
                        if not data:
                            return
                        peers[source].sendall(data)

    proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    thread.start()
    cleanup(proxy.server_close)
    cleanup(thread.join)
    cleanup(proxy.shutdown)
    return f"http://127.0.0.1:{proxy.server_port}", requests
