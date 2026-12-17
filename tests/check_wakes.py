"""wakes are for motes: an orb burning 100% cpu gets no wake, its mote at 100% does.
one frozen frame: wake glyphs (•∙ - ring tracks only ever use ·) sitting on a hot body's own ring,
near it, count as its tail. bodies and labels are taken out first, from AKASHA_DEBUG_LAYOUT's exact
geometry, read in a moment when two dumps in a row agree so the screen and the dump match."""

import json
import math
import os
import tempfile

from tui import Report, Tui, fixture

SPACEMOD = 2.3
WAKE_REACH = 16 * 0.9 + 1
dump = os.path.join(tempfile.mkdtemp(), "layout.json")


def still(t):
    """the dump, once two in a row agree on every cell (positions ease by hairs, so cells only)"""
    prev = None
    for _ in range(10):
        t.pump(0.3)
        with open(dump) as f:
            doc = json.load(f)["nodes"]
        cells = [(n["name"], n["x"], n["y"], n["lx"], n["label"]) for n in doc]
        if cells == prev:
            return {n["name"]: n for n in doc}
        prev = cells
    return None


r = Report("wakes")
with fixture("wakes") as root, Tui(["--no-splash", "--root", str(root)], env={"AKASHA_DEBUG_LAYOUT": dump}) as t:
    t.pump(4)
    t.key(" ", 1.0)
    nodes = still(t)
    r.check(
        nodes is not None and {"hotorb", "hotmote"} <= set(nodes or {}), "caught a still frame with both hot bodies"
    )
    nodes = nodes or {}
    cover = set()
    for n in nodes.values():
        cover.add((n["x"], n["y"]))
        cover |= {(x, n["y"]) for x in range(n["lx"] - 1, n["lx"] + len(n["label"] or "") + 1)}

    def tail_cells(name):
        """wake glyphs on this body's ring, within a wake's reach of it"""
        n = nodes[name]
        ox, oy, rad = n["ox"], n["oy"], max(1.0, n["orad"])
        out = []
        for x, y, _c in t.cells("•∙"):
            if (x, y) in cover:
                continue
            if (
                abs(math.hypot((x - ox) / SPACEMOD, y - oy) - rad) <= 0.8
                and math.hypot((x - n["x"]) / SPACEMOD, y - n["y"]) <= WAKE_REACH
            ):
                out.append((x, y))
        return out

    if nodes:
        mote = set(tail_cells("hotmote"))
        orb = [c for c in tail_cells("hotorb") if c not in mote]
        r.check(len(mote) >= 3, "a mote at 100% cpu has a wake", f"{len(mote)} cells")
        r.check(not orb, "an orb at 100% cpu has none", f"{len(orb)} cells {orb[:4]}")
r.done()
