"""traffic shows as lightning that strikes and fades - not a constant glow, not dead"""

import os

from tui import FIXTURES, Report, Tui

r = Report("lightning")
with Tui(["--no-splash"], script=os.path.join(FIXTURES, "fakenet.py")) as t:
    t.pump(2)
    t.wheel(-1, n=5, wait=0.12)
    t.pump(2.5)
    series = []
    for _ in range(60):
        t.pump(0.05)
        series.append(sum(1 for _, _, c in t.cells("─│╱╲╭╮╰╯", top=3, bottom=t.rows - 5) if c.fg == "brown"))
    lit = sum(1 for n in series if n)
    r.note(f"lit cells per frame: {series}")
    r.check(lit > 3, "bolts actually strike", f"{lit}/60 frames lit")
    r.check(lit < 58 or len(set(series)) > 5, "and flicker instead of glowing steadily")
r.done()
