"""network view on the synthetic network: enter by zooming out, tab hosts (the selected route bright, its
lights running outward), walk hops, zoom back in"""

import json
import os
import re
import tempfile

from tui import FIXTURES, Report, Tui

dump = os.path.join(tempfile.mkdtemp(), "layout.json")


def panels(t):
    """cells the info box, the log pane's header and the divider take: their lines aren't routes"""
    rows = t.text().splitlines()
    out = set()
    if rows and rows[0].startswith("╭"):
        right = rows[0].index("╮") if "╮" in rows[0] else len(rows[0])
        bottom = next((y for y, line in enumerate(rows) if line.startswith("╰")), 0)
        out |= {(x, y) for y in range(bottom + 1) for x in range(right + 1)}
    dx = t.divider()
    if dx is not None:
        out |= {(dx, y) for y in range(t.rows - 2)}
    for y, line in enumerate(rows):
        m = re.match(r" ─ [^─]+─*", line)
        if m:
            out |= {(x, y) for x in range(m.end())}
    return out


def reached(t):
    """which traced hosts have a route line arriving near them on screen (two cells: a hop's label
    can sit over the last cell of a route)"""
    with open(dump) as f:
        doc = json.load(f)
    skip = panels(t)
    out = set()
    for key in doc["routes"]:
        x, y = doc["screen"][key]
        if any(
            0 <= y + dy < t.rows - 2
            and 0 <= x + dx < t.cols
            and (x + dx, y + dy) not in skip
            and t.cell(x + dx, y + dy).data in "─│╱╲╭╮╰╯┴┬┤├┼"
            for dx in (-2, -1, 0, 1, 2)
            for dy in (-2, -1, 0, 1, 2)
        ):
            out.add(key)
    return out, {k for k, p in doc["routes"].items()}, doc["routes"]


r = Report("network view")
with Tui(["--no-splash"], script=os.path.join(FIXTURES, "fakenet.py"), env={"AKASHA_DEBUG_LAYOUT": dump}) as t:
    t.pump(2)
    for _ in range(3):
        t.key("e", 1.0)
        if "network: quiet" in t.status():
            break
    arrows = sum(1 for _ in t.cells("→↗↑↖←↙↓↘", top=1, bottom=t.rows - 5))
    r.check(arrows > 0, "quiet mode: arrows point at the hosts", f"{arrows} arrows")
    t.wheel(-1, n=5, wait=0.12)
    t.pump(1.5)
    r.check("network view" in t.status(), "zooming out switches to the network view")
    r.check(len(t.cells("◦")) >= 5, "hops drawn", f"{len(t.cells('◦'))} hops")
    r.check("1ms" in t.map_text() and "10ms" in t.map_text(), "latency rings labelled")

    lines_all = len(t.cells("─│╱╲╭╮╰╯", top=1, bottom=t.rows - 5))
    t.key("tab", 1.5)
    host = t.panel_title()
    r.check(bool(host), "tab selects a host", str(host))
    lines_one = len(t.cells("─│╱╲╭╮╰╯", top=1, bottom=t.rows - 5))
    r.check(lines_one < lines_all, "other routes hide while one is selected", f"{lines_all} -> {lines_one} cells")
    skip = panels(t)

    def lit():
        return {(x, y) for x, y, c in t.cells("─│╭╮╰╯┴┬┤├┼", top=1, bottom=t.rows - 5)
                if c.fg == "brightblue" and c.bold and (x, y) not in skip}  # fmt: skip

    frames = []
    for _ in range(4):
        frames.append(lit())
        t.pump(0.2)
    r.check(all(frames), "the selected route is drawn in bright blue", str([len(f) for f in frames]))
    r.check(len({frozenset(f) for f in frames}) > 1, "...and its lights move along it")
    t.key("tab", 1.2)
    walked = t.panel_title()
    r.check(walked != host, "tab again moves to another host", str(walked))
    t.key("up", 1.2)
    hop = t.panel_title()
    r.check(bool(hop) and hop.count(".") == 3, "↑ walks onto a hop", str(hop))
    r.check("hop " in t.text(0, 8) and "through here" in t.text(0, 12), "hop info panel")
    r.check("1 routes pass" not in t.text() and "2 route passes" not in t.text(), "route(s) pass(es) grammar")
    for _ in range(2):
        got, every, routes = reached(t)
        through = {k for k, p in routes.items() if hop in p}
        r.check(
            got == through and len(through) > 1,
            f"selecting {hop} shows all {len(through)} routes through it",
            f"drawn to {sorted(got)}; through it {sorted(through)}",
        )
        bright = set()
        for _ in range(12):
            bright |= {(x, y) for x, y, c in t.cells("─│╭╮╰╯┴┬┤├┼") if c.fg == "brightblue"}
            with open(dump) as f:
                screen = json.load(f)["screen"]
            near = {k for k in through if any((screen[k][0] + dx, screen[k][1] + dy) in bright
                                               for dx in range(-2, 3) for dy in range(-2, 3))}  # fmt: skip
            if walked in near:
                break
            t.pump(0.15)
        r.check(near == {walked}, f"on {hop}, only the route in play is bright", f"bright near {sorted(near)}")
        t.key("up", 1.2)
        hop = t.panel_title()
    t.key("down", 1.2)
    t.key("down", 1.2)
    t.key("down", 1.2)
    r.check(t.panel_title() != hop, "↓ walks back out")
    t.key("esc")
    zs = []
    for _ in range(10):
        t.wheel(+1, wait=0.25)
        zs.append("network view" in t.status())
    r.check(zs[:4] == [True] * 4, "plenty of zoom-in room before leaving", str(zs))
    r.check(not zs[-1], "zooming in far enough returns to the process view")
r.done()
