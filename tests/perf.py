"""akasha's own cpu + how many bytes/s it pushes at the terminal, over 10s. pass akasha args through,
e.g. `python3 tests/perf.py --root $(pgrep -f bigtree) --depth 3`"""

import os
import sys

from tui import Tui


def ticks(pid):
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return int(f[11]) + int(f[12])


with Tui(["--no-splash", *sys.argv[1:]], cols=200, rows=55) as t:
    t.pump(3)
    t0, c0 = os.times().elapsed, ticks(t.pid)
    sent = [0]
    feed = t.stream.feed
    t.stream.feed = lambda b: (sent.__setitem__(0, sent[0] + len(b)), feed(b))
    t.pump(10)
    dt = os.times().elapsed - t0
    print(
        f"akasha cpu {100 * (ticks(t.pid) - c0) / os.sysconf('SC_CLK_TCK') / dt:5.1f}%   "
        f"terminal traffic {sent[0] / dt / 1024:6.1f} KiB/s"
    )
