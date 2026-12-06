"""Run the launcher in a private Windows console and check its control events."""

import ctypes
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid
from ctypes import wintypes


@contextmanager
def private_event():
    name = str(uuid.uuid4())
    create = ctypes.windll.kernel32.CreateEventW
    create.restype = wintypes.HANDLE
    handle = create(None, True, False, name)
    assert handle
    try:
        os.set_handle_inheritable(handle, True)
        yield name, handle
    finally:
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))


def received_private_handle():
    candidate = int(os.environ["PROBE_HANDLE"])
    open_event = ctypes.windll.kernel32.OpenEventW
    open_event.restype = wintypes.HANDLE
    reference = open_event(0x00100000, False, os.environ["PROBE_EVENT"])  # SYNCHRONIZE
    assert reference
    try:
        # The new reference can occupy the missing handle's slot.
        return reference != candidate and ctypes.windll.kernelbase.CompareObjectHandles(
            wintypes.HANDLE(candidate), wintypes.HANDLE(reference))
    finally:
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(reference))


def probe(launcher):
    kernel = ctypes.windll.kernel32
    output = kernel.GetStdHandle(-11)
    mode = wintypes.DWORD()
    assert kernel.GetConsoleMode(output, ctypes.byref(mode))
    original = mode.value
    try:
        assert kernel.SetConsoleMode(output, original & ~4)
        subprocess.run([launcher, "--help"], check=True, timeout=8)
        assert kernel.GetConsoleMode(output, ctypes.byref(mode))
        assert mode.value == original & ~4
    finally:
        kernel.SetConsoleMode(output, original)

    with private_event() as (name, handle):
        env = dict(os.environ, PROBE_EVENT=name, PROBE_HANDLE=str(handle),
                   PROBE_OUTPUT_MODE=str(original & ~4))
        assert kernel.SetConsoleMode(output, original & ~4)
        subprocess.run([sys.executable, __file__, "--positive-control"], env=env, close_fds=False,
                       check=True, timeout=8)
        with subprocess.Popen([launcher, "resume", env["FIXTURE_THREAD"]], env=env, close_fds=False,
                              creationflags=subprocess.CREATE_NEW_PROCESS_GROUP) as child:
            try:
                deadline = time.monotonic() + 15
                while not Path("token").exists() and child.poll() is None:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("The TUI did not start")
                    time.sleep(0.05)
                assert Path("token").exists(), f"Launcher exited with status {child.returncode}"
                os.kill(child.pid, signal.CTRL_BREAK_EVENT)
                assert child.wait(timeout=8) == 0x12345678
                assert Path("break").exists()
            finally:
                child.kill()
                kernel.SetConsoleMode(output, original)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--positive-control":
            assert received_private_handle()
        else:
            probe(sys.argv[1])
    except BaseException:
        import traceback
        with Path("probe.log").open("a", encoding="utf-8") as log:
            traceback.print_exc(file=log)
        raise
