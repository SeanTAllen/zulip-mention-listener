"""Process ownership and locking for the macOS launchers."""

from contextlib import closing
import fcntl
import os
import select
import signal
import subprocess
import sys
import tempfile
import time


def supervise(owner, timeout, command, codex=False):
    os.setsid()
    signals = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
    with closing(select.kqueue()) as queue:
        changes = []
        for sig in signals:
            changes.append(select.kevent(sig, filter=select.KQ_FILTER_SIGNAL,
                                         flags=select.KQ_EV_ADD))
        changes.append(select.kevent(owner, filter=select.KQ_FILTER_PROC,
                                     flags=select.KQ_EV_ADD, fflags=select.KQ_NOTE_EXIT))
        try:
            queue.control(changes, 0, 0)
        except ProcessLookupError:
            return 1
        for sig in signals:
            signal.signal(sig, lambda signum, frame: None)
        if os.getppid() != owner:
            return 1

        child = subprocess.Popen(command, start_new_session=True)
        try:
            # Only the child owns the command's pipes. A waiting supervisor must
            # not keep enrollment output or the startup handshake open.
            for fd in (0, 1, 2):
                if fd != queue.fileno():
                    os.closerange(fd, fd + 1)
            deadline = time.monotonic() + timeout if timeout else None
            exited = select.kevent(child.pid, filter=select.KQ_FILTER_PROC,
                                   flags=select.KQ_EV_ADD, fflags=select.KQ_NOTE_EXIT)
            try:
                queue.control([exited], 0, 0)
            except ProcessLookupError:
                events = [exited]
            else:
                remaining = None if deadline is None else max(0, deadline - time.monotonic())
                events = queue.control(None, len(changes) + 1, remaining)
            if any(event.filter == select.KQ_FILTER_PROC and event.ident == child.pid for event in events):
                if codex:
                    # A killed worker cannot run its trap to stop the private server.
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                status = child.wait()
                return status if status >= 0 else 128 - status
        finally:
            if child.returncode is None:
                # Keep the group leader unreaped until the final signal. Its PID then
                # stays reserved even if a grandchild ignores TERM.
                try:
                    os.killpg(child.pid, signal.SIGTERM)
                    time.sleep(2.5)
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
    return 1


def main():
    mode, *args = sys.argv[1:]
    if mode == "lock":
        try:
            fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 1
        return 0
    owner = int(args.pop(0))
    if mode == "codex":
        worker, thread = args
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="zulip-codex.") as directory:
            return supervise(owner, 0, [worker, str(os.getpid()), thread, directory], codex=True)
    timeout = int(args.pop(0))
    return supervise(owner, timeout, args)


if __name__ == "__main__":
    sys.exit(main())
