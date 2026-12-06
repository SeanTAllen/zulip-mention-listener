"""Serve synthetic SSH registration and enrollment replies for the archive tests."""

import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import time


home = Path(os.environ["FIXTURE_HOME"])
args = sys.argv[1:]
with (home / "ssh-args").open("a", encoding="utf-8") as stream:
    print(json.dumps(args), file=stream)
if args[-1] == "pony-zulip-register-environment":
    key = sys.stdin.buffer.read().decode().strip()
    (home / "registered").write_text(key)
    blob = base64.b64decode(key.split()[1], validate=True)
    print(json.dumps({"environment": hashlib.sha256(blob).hexdigest(),
                      "host": "broker.invalid", "host_key": key}))
else:
    request = json.load(sys.stdin)
    (home / "request").write_text(json.dumps(request))
    if os.getenv("HOLD_REQUEST"):
        (home / "holding").write_text(str(os.getpid()))
        while not (home / "release").exists():
            time.sleep(0.02)
    if (home / "reject").exists():
        print("fixture-private-marker-stdout")
        print("fixture-private-marker-stderr", file=sys.stderr)
        sys.exit(1)
    if (home / "reply.json").exists():
        sys.stdout.write((home / "reply.json").read_text())
    elif request == {"operation": "check"}:
        key = (home / "registered").read_text()
        print(json.dumps({"service": "zulip-enrollment", "site": "https://fixture.example",
                          "environment": hashlib.sha256(base64.b64decode(key.split()[1])).hexdigest()}))
    else:
        suffix = hashlib.sha256(request["capability"].encode()).hexdigest()[:40]
        print(json.dumps({"site": "https://fixture.example", "email": f"agent-{suffix}-bot@fixture.example",
                          "key": "a" * 32}))
