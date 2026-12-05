import argparse
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import uuid


BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
from zulip_windows import native_program  # noqa: E402


def main():
    parser = argparse.ArgumentParser(prog="zulip-agy", description="Run as an Antigravity conversation daemon.")
    parser.add_argument("name")
    name = parser.parse_args().name
    if not name:
        parser.error("Supply a bot display name.")
    try:
        cid = str(uuid.UUID(os.environ["ANTIGRAVITY_CONVERSATION_ID"]))
        if not all(os.environ.get(k) for k in ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN")):
            raise ValueError
    except (ValueError, KeyError):
        parser.error("Start this command as a daemon inside Antigravity.")
    api = native_program("agy.exe")
    if not api:
        parser.error("The native Antigravity CLI must be on PATH.")
    directory = Path.home() / ".cache/zulip-mention-listener"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"agy-{cid}.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            parser.error("Another listener owns this conversation or the lock is unavailable.")
        helper = Path.home() / ".agents/skills/zulip/zulip-enroll.py"
        env = os.environ.copy()
        git_tools = Path(os.environ["ProgramFiles"]) / "Git/usr/bin"
        if git_tools.is_dir():
            env["PATH"] = str(git_tools) + os.pathsep + env["PATH"]
        profile = subprocess.check_output([sys.executable, helper, "--session", "antigravity:"+cid, "--", name],
                                          env=env, text=True).strip()
        print(f"Zulip profile: {profile}", file=sys.stderr, flush=True)
        listener = BIN / "zulip-mention-listener.exe"
        with subprocess.Popen([listener, "--profile", profile], stdout=subprocess.PIPE, encoding="utf-8") as worker:
            for line in worker.stdout:
                text = line.rstrip("\r\n")
                if text.startswith(("Zulip mention: https://", "Zulip topic reply: https://")):
                    try:
                        subprocess.run([api, "agentapi", "send-message", cid, text], stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=20)
                    except (OSError, subprocess.SubprocessError):
                        print("Could not confirm notice delivery. Check Zulip before restarting.", file=sys.stderr, flush=True)
                        worker.kill()
                        return 1
                else:
                    print(text, file=sys.stderr, flush=True)
            return worker.wait()


if __name__ == "__main__":
    try:
        status = main()
    except SystemExit as error:
        status = error.code
    except Exception as error:
        print(f"Could not run zulip-agy: {error}", file=sys.stderr, flush=True)
        status = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)
