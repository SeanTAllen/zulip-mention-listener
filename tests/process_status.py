import subprocess


def process_running(pid):
    rows = subprocess.check_output(["ps", "-A", "-o", "pid=,stat="], text=True)
    for row in rows.splitlines():
        number, state = row.split()
        if int(number) == pid:
            return not state.startswith("Z")
    return False
