import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import urllib.request


def package_windows_launchers(binaries, native):
    for launcher in ("zulip-codex", "zulip-agy"):
        shutil.copy2(native / f"{launcher}.exe", binaries)
        shutil.copy2(Path("windows") / f"{launcher}.py", binaries)
    shutil.copy2(Path("windows/zulip_windows.py"), binaries)
    shutil.copy2(Path("windows/zulip-listener.ps1"), binaries)
    wheel = "websockets-15.0.1-py3-none-any.whl"
    url = "https://files.pythonhosted.org/packages/fa/a8/5b41e0da817d64113292ab1f8247140aac61cbf6cfd085d6a0fa77f4984f/"
    with urllib.request.urlopen(url + wheel, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != "f7a866fbc1e97b5c617ee4116daaa09b722101d4a3c170c787450ba409f9736f":
        raise ValueError("Unexpected websockets wheel digest")
    (binaries / "websockets.zip").write_bytes(data)


def package(target, version):
    name = "zulip-mention-listener"
    with tempfile.TemporaryDirectory() as staging:
        root = Path(staging) / name
        binaries = root / "bin"
        binaries.mkdir(parents=True)
        shutil.copy2("LICENSE", root)
        for metadata in (Path(".claude-plugin/plugin.json"), Path("monitors/monitors.json"), Path("hooks/hooks.json")):
            (root / metadata.parent).mkdir()
            shutil.copy2(metadata, root / metadata)

        archive_format = "gztar"
        if target.startswith("windows-"):
            archive_format = "zip"
            native = Path("build/package")
            shutil.copy2(native / f"{name}.exe", binaries)
            package_windows_launchers(binaries, native)
            for dll in native.glob("*.dll"):
                shutil.copy2(dll, binaries)
            executable = f'"${{CLAUDE_PLUGIN_ROOT}}/bin/{name}"'
            for metadata in ("monitors/monitors.json", "hooks/hooks.json"):
                path = root / metadata
                config = json.loads(path.read_text())
                commands = config if isinstance(config, list) else [
                    hook for groups in config["hooks"].values() for group in groups for hook in group["hooks"]
                ]
                for entry in commands:
                    if entry["command"].count(executable) != 1:
                        raise ValueError(f"Cannot locate the listener in {metadata}")
                    entry["command"] = entry["command"].replace(executable, executable[:-1] + '.exe"')
                path.write_text(json.dumps(config, indent=2) + "\n")
        else:
            linux = target.startswith("linux-")
            shutil.copy2((Path("build/musl") if linux else Path("bin")) / name, binaries)
            if not linux:
                shutil.copy2(Path("bin/zulip-darwin.py"), binaries)
            for launcher in ("zulip-codex", "zulip-codex-worker", "zulip-agy"):
                shutil.copy2(Path("bin") / launcher, binaries)

        output = Path("dist") / f"{name}-{target}-ponyc-{version}"
        output.parent.mkdir(exist_ok=True)
        shutil.make_archive(str(output), archive_format, staging, name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=[
        "linux-x64-musl", "linux-arm64-musl", "macos-x64", "macos-arm64", "windows-x64", "windows-arm64",
    ])
    parser.add_argument("version")
    args = parser.parse_args()
    package(args.target, args.version)
