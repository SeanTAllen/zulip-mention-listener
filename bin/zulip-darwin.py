"""Supervise the private Codex worker on macOS."""

from contextlib import closing
import os
import select
import signal
import subprocess
import sys
import tempfile
import time


def supervise(owner, command):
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
            # not keep the startup handshake open.
            for fd in (0, 1, 2):
                if fd != queue.fileno():
                    os.closerange(fd, fd + 1)
            exited = select.kevent(child.pid, filter=select.KQ_FILTER_PROC,
                                   flags=select.KQ_EV_ADD, fflags=select.KQ_NOTE_EXIT)
            try:
                queue.control([exited], 0, 0)
            except ProcessLookupError:
                events = [exited]
            else:
                events = queue.control(None, len(changes) + 1)
            if any(event.filter == select.KQ_FILTER_PROC and event.ident == child.pid for event in events):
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
    _, owner, worker, thread = sys.argv[1:]
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="zulip-codex.") as directory:
        return supervise(int(owner), [worker, str(os.getpid()), thread, directory])


if __name__ == "__main__":
    sys.exit(main())
