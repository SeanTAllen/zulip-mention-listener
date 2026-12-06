import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys


target, = sys.argv[1:]
digests = {
    "linux-arm64-musl": "02715ad82ec16629f3e7a24586e937307ee8f238ee90fd190d45f90cca910f55",
    "linux-x64-musl": "95b07bf7d1b56efbc3d782f6262146836ad6e4395eea3d285fb2feb1460ffb65",
    "macos-arm64": "518a503be2b4121f60922daae9907cbfab4cc22fcb0163dc7cc8de2b30082a22",
    "macos-x64": "29cd8854d41cc017406f22a61f9c93791d1a636cb41ff946f06cb6c00f5b7ccc",
    "windows-arm64": "e79c701bae6c7011982c4d1a3b2849c88d6334f2f49b9bdeb59a3a117d30be31",
    "windows-x64": "4963c08f4f3854bfac762ebe5466e06017d2f8649854bd36a5985de3a114c899",
}
root = Path(os.environ["RUNNER_TEMP"]) / "previous-listener"
suffix = "zip" if target.startswith("windows") else "tar.gz"
archive = root / f"zulip-mention-listener-0.2.0-{target}.{suffix}"
root.mkdir(exist_ok=True)
subprocess.run(["gh", "release", "download", "0.2.0", "--repo", "SeanTAllen/zulip-mention-listener",
                "--pattern", archive.name, "--dir", root, "--clobber"], check=True)
if hashlib.sha256(archive.read_bytes()).hexdigest() != digests[target]:
    raise SystemExit("Unexpected digest for the released listener")
shutil.unpack_archive(archive, root)
listener = root / "zulip-mention-listener/bin/zulip-mention-listener"
if target.startswith("windows"):
    listener = listener.with_suffix(".exe")
with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
    print(f"ZML_LEGACY_BINDING={listener}", file=env)
