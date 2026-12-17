"""PANELS = "left": the system stats stack into one column down the left, the log pane under them,
and the map centers in what's left. switching the panels off glides the map back to the middle
(nothing jumps). a line runs down the column's right edge, the log header joining it (─┤), and the
map stops at it.
PANELS = "corners" keeps the four corners, each in a round-cornered box, and a centered map."""

from tui import Report, Tui, config


def middle(t):
    """the center disc's middle column, from its rim"""
    xs = [x for x, _, _ in t.cells("░")]
    return (min(xs) + max(xs)) / 2 if xs else None


def stats(t):
    rows = t.text().splitlines()
    return {k: next((i for i, line in enumerate(rows) if line.lstrip().startswith(k + " ")), None) for k in
            ("cpu", "mem", "net", "procs")}  # fmt: skip


r = Report("panels")
base = dict(depth=2, log_lines=10, net_on=False, show_hud=True, logs=True)
with Tui(["--no-splash"], cols=160, rows=48, env={"AKASHA_CONFIG": config(panels="left", **base)}) as t:
    t.pump(2.0)
    at = stats(t)
    r.check(None not in at.values() and at["cpu"] < at["mem"] < at["net"] < at["procs"],
            "cpu, memory, io and tasks stack in one column", str(at))  # fmt: skip
    rows = t.text().splitlines()
    r.check(all(line.startswith(" ") and line[1:2].strip() for line in rows[at["cpu"] : at["cpu"] + 1]),
            "...down the left edge")  # fmt: skip
    right = [line[110:] for line in rows[:4]]
    r.check(not any("mem " in line for line in right), "nothing left in the top-right corner")
    mid = middle(t)
    r.check(mid is not None and abs(mid - (50 + (160 - 50) / 2)) <= 2, "the map centers right of them", f"x {mid}")
    pane = next((i for i, line in enumerate(rows) if line.startswith(" ─ ")), None)
    r.check(pane is not None and pane > at["procs"] and pane == t.rows - 2 - 10 - 1,
            "the log pane sits under them, down to the status bar", f"row {pane}")  # fmt: skip
    line = [y for x, y, _ in t.cells("│┤") if x == 50]
    r.check(len(line) == t.rows - 2, "a line down the column's right edge, top to the status bar",
            f"{len(line)} of {t.rows - 2} rows at x 50")  # fmt: skip
    r.check(t.screen.buffer[pane][50].data == "┤" and t.screen.buffer[pane][49].data == "─",
            "the log header runs into it", repr(rows[pane][44:52]) if pane is not None else "")  # fmt: skip
    r.check(all(ln[49:50] == " " for ln in rows[at["cpu"] : at["procs"] + 1]), "...with a gap before it")
    inside = [(x, y) for x, y, _ in t.cells("●⬤•◌○◦◉✧✦✶✷░·") if x < 50]
    r.check(not inside, "nothing of the map is drawn inside the column", str(inside[:6]))
    t.key("x", 0.05)
    t.key("j", 0.05)
    seen = []
    for _ in range(14):
        seen.append(middle(t))
        t.pump(0.08)
    seen = [x for x in seen if x is not None]
    steps = [abs(b - a) for a, b in zip(seen, seen[1:])]
    r.check(abs(seen[-1] - 80) <= 2, "panels off: the map glides back to the middle", f"{seen[0]} -> {seen[-1]}")
    r.check(max(steps, default=0) <= 12 and len([s for s in steps if s]) >= 3, "...in steps, not a jump",
            str([round(s) for s in steps]))  # fmt: skip

for cols in (100, 72):
    with Tui(["--no-splash"], cols=cols, rows=40, env={"AKASHA_CONFIG": config(panels="left", **base)}) as t:
        t.pump(2.0)
        for what in ("the stats stay", "the info panel stays"):
            dx = t.divider()
            over = [y for y in range(t.rows - 2) if t.cell(dx, y).data not in "│┤"] if dx is not None else None
            r.check(over == [], f"{cols} columns: {what} inside the line", f"line at {dx}, crossed on rows {over}")
            r.check(all(t.cell(dx - 1, y).data == " " for y in range(t.rows - 2) if t.cell(dx, y).data == "│"),
                    "...with a gap before it")  # fmt: skip
            t.key("tab", 1.0)
        lines = t.text(0, 15)
        r.check("pid " in lines and "ppid" in lines, f"{cols} columns: the info panel still says it all", lines[:60])

with Tui(["--no-splash"], cols=160, rows=48, env={"AKASHA_CONFIG": config(panels="corners", **base)}) as t:
    t.pump(2.0)
    rows = t.text().splitlines()
    r.check(any("mem " in line[100:] for line in rows[:3]), "corners: memory top right")
    at = lambda y, x: t.screen.buffer[y][x].data
    bottom = t.rows - 3
    corners = (at(0, 0), at(0, t.cols - 1), at(bottom, 0), at(bottom, t.cols - 1))
    r.check(corners == ("╭", "╮", "╰", "╯"), "corners: each block in a round-cornered box", str(corners))
    r.check(rows[1].startswith("│ cpu") and rows[1].rstrip().endswith("│"), "...with the stats inside", rows[1][:30])
    r.check(not t.cells("┤"), "corners: no divider")
    mid = middle(t)
    r.check(mid is not None and abs(mid - 80) <= 2, "corners: the map in the middle", f"x {mid}")
r.done()
