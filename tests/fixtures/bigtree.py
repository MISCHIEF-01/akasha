"""~400 processes (16 x 6 x 3 + a burner) for perf and lane-splitting"""

import subprocess
import sys
import time


def parent(n, child):
    """python source that starts n copies of `child` (more python source), then waits"""
    return "\n".join(
        [
            "import subprocess, sys, time",
            f"ps = [subprocess.Popen([sys.executable, '-c', {child!r}]) for _ in range({n})]",
            "time.sleep(60)",
        ]
    )


code1 = parent(6, parent(3, "import time; time.sleep(60)"))
ks = [subprocess.Popen([sys.executable, "-c", code1]) for _ in range(16)]
ks.append(
    subprocess.Popen([sys.executable, "-c", "t=__import__('time').time()\nwhile __import__('time').time()-t<60: pass"])
)
time.sleep(60)
