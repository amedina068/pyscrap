"""Run one Python snippet in several processes that start at the same moment."""

import subprocess
import sys
import time
from pathlib import Path

WAIT = "from pathlib import Path\nwhile not Path({go!r}).exists():  # spin, so all start together\n    pass\n"


def race(tmp_path: Path, code: str, count: int = 2) -> list[tuple[int, str, str]]:
    """Return (exit code, stdout, stderr) for each process."""
    go = tmp_path / "go"
    args = [sys.executable, "-c", WAIT.format(go=str(go)) + code]
    procs = [
        subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(count)
    ]
    time.sleep(0.5)  # Each process imports its modules and reaches the spin loop.
    go.touch()
    outputs = [proc.communicate(timeout=30) for proc in procs]
    return [(proc.returncode, out, err) for proc, (out, err) in zip(procs, outputs, strict=True)]
