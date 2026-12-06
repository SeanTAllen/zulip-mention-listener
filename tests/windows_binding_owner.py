"""Run the Windows binding cleanup test with query-only access to two owners."""

import ctypes
from ctypes import wintypes
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from test_binding import EXECUTABLE, environment, hook


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
security = ctypes.WinDLL("advapi32", use_last_error=True)
kernel.GetCurrentProcess.restype = wintypes.HANDLE
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel.OpenProcess.restype = wintypes.HANDLE
security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
security.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.c_void_p, ctypes.c_void_p]
security.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
security.SetKernelObjectSecurity.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
kernel.LocalFree.argtypes = [ctypes.c_void_p]


def check(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())


def query_only_owner():
    descriptor = ctypes.c_void_p()
    check(security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        "D:(A;;0x1000;;;WD)", 1, ctypes.byref(descriptor), None))
    try:
        check(security.SetKernelObjectSecurity(kernel.GetCurrentProcess(), 4, descriptor))
    finally:
        kernel.LocalFree(descriptor)
    print("ready", flush=True)
    sys.stdin.buffer.read()
    sys.exit(int(sys.argv[1]))


def verify():
    # A debug privilege would bypass the owner's process permissions.
    token = wintypes.HANDLE()
    check(security.OpenProcessToken(kernel.GetCurrentProcess(), 0x20, ctypes.byref(token)))
    try:
        check(security.AdjustTokenPrivileges(token, True, None, 0, None, None))
    finally:
        kernel.CloseHandle(token)

    with tempfile.TemporaryDirectory() as name, ExitStack() as stack:
        home = Path(name)
        env = environment(home)
        directory = home / ".config/pony-zulip/claude-monitors"
        records = {}
        for code in (0, 259):
            owner = stack.enter_context(subprocess.Popen([sys.executable, __file__, str(code)],
                                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE))
            stack.callback(owner.kill)
            assert owner.stdout.readline().strip() == b"ready"
            handle = kernel.OpenProcess(0x101000, False, owner.pid)
            if handle:
                kernel.CloseHandle(handle)
                raise AssertionError("fixture granted synchronization access")
            assert ctypes.get_last_error() == 5
            hook(dict(env, CLAUDE_PID=str(owner.pid)), "start", "B")
            record, = directory.glob(f"{owner.pid}-*")
            records[code] = record
            owner.communicate(timeout=10)
            assert owner.returncode == code

        hook(env, "start", "A")
        live, = directory.glob(f"{os.getpid()}-*")
        # A wrong birth time proves cleanup inspected the ambiguous PID.
        pid, stamp = records[259].name.split("-")
        mismatch = directory / f"{pid}-{int(stamp) + 1}"
        mismatch.touch()
        with subprocess.Popen([EXECUTABLE, "--claude"], env=dict(env, CLAUDE_CODE_SESSION_ID="A"),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as monitor:
            try:
                deadline = time.monotonic() + 10
                while (records[0].exists() or mismatch.exists()) and time.monotonic() < deadline:
                    time.sleep(0.02)
                remaining = set(directory.iterdir())
                assert remaining == {live, records[259]}, remaining
            finally:
                monitor.kill()
                monitor.communicate(timeout=5)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        query_only_owner()
    else:
        verify()
