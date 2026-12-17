"""starts on the real system, draws, nothing teleports, help + keys render, quits clean"""

import math

from tui import Report, Tui

r = Report("smoke")
with Tui(["--no-splash"], cols=150, rows=46) as t:
    t.pump(2.5)
    r.check("akasha" in t.status(), "status bar drawn", t.status().strip()[:60])
    r.check("quit" in t.keybar(), "key guide drawn on the bottom row")
    t.key("i")
    BODY = "·•●⬤◉◌○"
    edge = (t.divider() or -1) + 6
    snaps = []
    for _ in range(5):
        snaps.append([(x, y) for x, y, _ in t.cells(BODY, top=1) if x > edge])
        t.pump(1.0)
    worst = 0.0
    for a, b in zip(snaps, snaps[1:]):
        for x, y in a:
            worst = max(worst, min((abs(y - y2) + abs(x - x2) / 2.3 for x2, y2 in b), default=0))
    r.check(worst < 4.0, "no teleporting between 1s snapshots", f"worst nearest-move {worst:.1f} rows")
    disc = [x for x, _, _ in t.cells("░")]
    cx, cy = (min(disc) + max(disc)) / 2 if disc else t.cols // 2, (t.rows - 2) // 2
    near = min((math.hypot((x - cx) / 2.3, y - cy) for x, y in snaps[-1]), default=99)
    r.check(near > 2.5, "nothing sitting on the center disc", f"closest body {near:.1f} rows out")
    t.key("?")
    r.check("controls" in t.text(), "help overlay opens on ?")
    t.key("?")
    st = t.quit()
r.check(st == 0, "quits with q, exit status 0", str(st))
r.done()
