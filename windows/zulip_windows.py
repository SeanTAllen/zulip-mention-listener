import os
from pathlib import Path


def native_program(name):
    for entry in os.get_exec_path():
        directory = Path(entry.strip('"'))
        if directory.is_absolute() and (directory / name).is_file():
            return directory / name
    return None
