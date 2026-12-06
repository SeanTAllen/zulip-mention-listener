from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile


SYSTEM_DLLS = {
    "advapi32.dll", "bcrypt.dll", "crypt32.dll", "dbghelp.dll", "iphlpapi.dll",
    "kernel32.dll", "ntdll.dll", "user32.dll", "ws2_32.dll",
}


def check(archive):
    with tempfile.TemporaryDirectory() as temp:
        with zipfile.ZipFile(archive) as package:
            package.extractall(temp)
        binaries = Path(temp) / "zulip-mention-listener" / "bin"
        packaged = {p.name.lower(): p for p in binaries.glob("*.dll")}
        pending = list(binaries.glob("*.exe"))
        required = set()
        while pending:
            binary = pending.pop()
            listing = subprocess.check_output(["dumpbin", "/nologo", "/dependents", binary], text=True)
            for name in re.findall(r"^    (\S+\.dll)\s*$", listing.lower(), re.MULTILINE):
                if name in SYSTEM_DLLS or name.startswith(("api-ms-win-", "ext-ms-win-")):
                    continue
                if name not in packaged:
                    raise ValueError(f"{binary.name} imports missing {name}")
                if name not in required:
                    required.add(name)
                    pending.append(packaged[name])
        extra = packaged.keys() - required
        if extra:
            raise ValueError(f"Unused DLLs in archive: {', '.join(sorted(extra))}")


if __name__ == "__main__":
    archive, = sys.argv[1:]
    check(archive)
