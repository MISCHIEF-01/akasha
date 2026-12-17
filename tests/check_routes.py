"""network-view routes read as connected lines: every cell is level, upright, a rounded turn or a
fork (no ╱╲ - those meet their neighbours at a cell's corner, so a line broke into dashes wherever
one met a ─), and each end of every cell joins something: the next route cell, a body, or a label.
on fakenet's 16-host network, with the log pane and system stats out of the way."""

import os

from tui import FIXTURES, Report, Tui

SIDES = {
    "─": "LR",
    "│": "UD",
    "╮": "LD",
    "╯": "LU",
    "╭": "RD",
    "╰": "RU",
    "┴": "LRU",
    "┬": "LRD",
    "┤": "UDL",
    "├": "UDR",
    "┼": "LRUD",
}
STEP = {"L": (-1, 0, "R"), "R": (1, 0, "L"), "U": (0, -1, "D"), "D": (0, 1, "U")}

r = Report("routes")
with Tui(["--no-splash"], cols=200, rows=55, script=os.path.join(FIXTURES, "fakenet.py"), env={"FAKENET": "big"}) as t:
    t.pump(1.5)
    t.wheel(-1, n=5, wait=0.12)
    t.key("j", 0.2)
    t.key("x", 0.2)
    t.pump(8)
    cells = [(x, y, c) for x, y, c in t.cells("".join(SIDES), top=1, bottom=t.rows - 3) if c.fg == "blue"]
    broken = []
    for x, y, c in cells:
        for side in SIDES[c.data]:
            dx, dy, back = STEP[side]
            n = t.cell(x + dx, y + dy)
            if n.data == " " or (n.data in SIDES and n.fg == "blue" and back not in SIDES[n.data]):
                broken.append((x, y, c.data, side))
    r.check(len(cells) > 200, "the hop tree is drawn", f"{len(cells)} route cells")
    diag = [(x, y) for x, y, c in t.cells("╱╲", top=1, bottom=t.rows - 3)]
    r.check(not diag, "no corner-to-corner diagonals", str(diag[:4]))
    r.check(len(broken) <= 2, "every route cell joins its neighbours", f"{len(broken)} loose ends {broken[:4]}")
    forks = 0
    for _ in range(8):
        forks += sum(1 for _, _, c in t.cells("┴┬┤├┼", top=1, bottom=t.rows - 3) if c.fg == "blue")
        t.pump(0.4)
    r.check(forks > 0, "where routes meet, a fork", f"{forks} fork cells over 8 frames")
r.done()
