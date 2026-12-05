import argparse
import json
from pathlib import Path
import shutil
import tempfile


def package(target, version):
    name = "zulip-mention-listener"
    with tempfile.TemporaryDirectory() as staging:
        root = Path(staging) / name
        binaries = root / "bin"
        binaries.mkdir(parents=True)
        shutil.copy2("LICENSE", root)
        for metadata in (Path(".claude-plugin/plugin.json"), Path("monitors/monitors.json")):
            (root / metadata.parent).mkdir()
            shutil.copy2(metadata, root / metadata)

        archive_format = "gztar"
        if target.startswith("windows-"):
            archive_format = "zip"
            native = Path("build/package")
            shutil.copy2(native / f"{name}.exe", binaries)
            for dll in native.glob("*.dll"):
                shutil.copy2(dll, binaries)
            monitor_file = root / "monitors/monitors.json"
            monitors = json.loads(monitor_file.read_text())
            monitor, = monitors
            executable = f'"${{CLAUDE_PLUGIN_ROOT}}/bin/{name}"'
            if monitor["command"].count(executable) != 1:
                raise ValueError("Cannot locate the listener in the Claude monitor command")
            monitor["command"] = monitor["command"].replace(executable, executable[:-1] + '.exe"')
            monitor_file.write_text(json.dumps(monitors, indent=2) + "\n")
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
