"""A local app-server connection for launcher tests."""

import base64
from email.parser import BytesHeaderParser
import hashlib
import json
import struct


class Observer:
    def __init__(self, connection):
        self.connection = connection
        self.reader = connection.makefile("rb")
        assert self.reader.readline() == b"GET / HTTP/1.1\r\n"
        lines = []
        while (line := self.reader.readline()) != b"\r\n":
            if not line:
                raise EOFError("Incomplete upgrade request")
            lines.append(line)
        self.headers = BytesHeaderParser().parsebytes(b"".join(lines))
        key = self.headers["Sec-WebSocket-Key"]
        proof = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        connection.sendall(b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
                           b"Upgrade: websocket\r\nSec-WebSocket-Accept: " + proof + b"\r\n\r\n")

    def close(self):
        self.reader.close()
        self.connection.close()

    def read(self, size):
        data = self.reader.read(size)
        if len(data) != size:
            raise EOFError("Observer disconnected")
        return data

    def receive(self):
        opcode, length = self.read(2)
        assert length & 128
        length &= 127
        if length == 126:
            length = struct.unpack(">H", self.read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self.read(8))[0]
        mask = self.read(4)
        return opcode, bytes(c ^ mask[i % 4] for i, c in enumerate(self.read(length)))

    def request(self):
        opcode, payload = self.receive()
        assert opcode == 0x81
        return json.loads(payload)

    def frame(self, opcode, payload):
        size = len(payload)
        length = (bytes([size]) if size < 126 else b"\x7e" + struct.pack(">H", size)
                  if size < 65536 else b"\x7f" + struct.pack(">Q", size))
        self.connection.sendall(bytes([opcode]) + length + payload)

    def send(self, message):
        self.frame(0x81, json.dumps(message).encode())
