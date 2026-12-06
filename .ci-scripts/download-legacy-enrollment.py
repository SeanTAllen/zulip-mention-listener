import hashlib
import os
from pathlib import Path
import urllib.request


revision = "db1a5a786ba79abd0397a95eead535a235605873"
url = f"https://raw.githubusercontent.com/SeanTAllen/claude/{revision}/skills/zulip/zulip-enroll.py"
with urllib.request.urlopen(url, timeout=30) as response:
    content = response.read()
if hashlib.sha256(content).hexdigest() != "2134a721de3ac474f6eb8acc0fc50b5a120bb60be86c30ace7ef57179a7aac41":
    raise SystemExit("Unexpected enrollment client digest.")
path = Path(os.environ["RUNNER_TEMP"]) / "previous-enroll.py"
path.write_bytes(content)
with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
    print(f"ZML_LEGACY_ENROLL={path}", file=env)
