"""A stand-in browser: a process whose command line reads `<dir>/chrome <seconds>`.

The cases about the browsers a run leaves behind need one that `reap.browser_name` calls
Chrome and that does nothing but wait. A symlink named `chrome` to `/bin/sleep` is that on
macOS and with GNU coreutils; where `sleep` is one entry of a multi-call binary (uutils on
current Ubuntu, BusyBox) it refuses to run under another name, and the interpreter running
the suite waits instead, under the same name.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def chrome(folder: Path) -> list[str]:
    """The argv that starts a stand-in browser in `folder`; append the seconds it waits."""
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "chrome"
    if not exe.is_symlink():
        os.symlink("/bin/sleep", exe)
    if os.readlink(exe) == "/bin/sleep":
        if subprocess.run([str(exe), "0"], capture_output=True).returncode == 0:
            return [str(exe)]
        exe.unlink()
        os.symlink(sys.executable, exe)
    return [str(exe), "-c", "import sys, time; time.sleep(float(sys.argv[1]))"]
