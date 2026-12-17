"""gpu: corner stats, per-process gpu% in labels (G) and the info panel, gpu in the sort cycle, and rays
on bodies busy on the card - from fakegpu's stand-in card, so it runs without nvidia hardware."""

import json
import os
import tempfile

from tui import FIXTURES, Report, Tui, fixture

RAYS = [(0, -1, "╷"), (0, 1, "╵"), (1, -1, "╱"), (-1, 1, "╱"), (-1, -1, "╲"), (1, 1, "╲")]
dump = os.path.join(tempfile.mkdtemp(), "layout.json")


def covered(nodes):
    """cells something gets drawn over a ray with: bodies, and labels (with their padding space)"""
    out = set()
    for n in nodes.values():
        out.add((n["x"], n["y"]))
        if n.get("label"):
            out |= {(x, n["y"]) for x in range(n["lx"] - 1, n["lx"] + len(n["label"]) + 1)}
    return out


def rays_at(t, n, cover):
    """(rays showing, rays that could show) for one body"""
    free = [
        (dx, dy, ch)
        for dx, dy, ch in RAYS[: n["k"]]
        if (n["x"] + dx, n["y"] + dy) not in cover and 0 <= n["y"] + dy < t.rows - 2
    ]
    miss = [
        f"({dx:+d},{dy:+d}) wanted {ch} got {t.cell(n['x'] + dx, n['y'] + dy).data!r}"
        for dx, dy, ch in free
        if t.cell(n["x"] + dx, n["y"] + dy).data != ch
    ]
    return len(free) - len(miss), len(free), miss


r = Report("gpu")
with (
    fixture("wakes") as root,
    Tui(
        ["--no-splash", "--root", str(root)],
        script=os.path.join(FIXTURES, "fakegpu.py"),
        env={"AKASHA_DEBUG_LAYOUT": dump},
    ) as t,
):
    t.pump(4)
    hud = t.text()
    r.check(
        "gpu   37.0%" in hud and "vram 3.0G/16G" in hud and "61°C" in hud and "120W" in hud,
        "system stats: gpu %, vram, temp, power",
        next((l.strip() for l in hud.splitlines() if "vram" in l), "no gpu line"),
    )

    t.key(" ", 1.0)
    nodes, prev = None, None
    for _ in range(8):
        t.pump(0.3)
        with open(dump) as f:
            cur = {n["name"]: {k: n[k] for k in ("x", "y", "lx", "label")} for n in json.load(f)["nodes"]}
        if cur == prev:
            nodes = cur
            break
        prev = cur
    r.check(nodes is not None, "caught the frame holding still")
    nodes = nodes or cur
    cover = covered(nodes)
    hot = {"hotorb": 6, "hotmote": 2}
    claimed = {
        name: {(nodes[name]["x"] + dx, nodes[name]["y"] + dy) for dx, dy, _ in RAYS[:k]} for name, k in hot.items()
    }
    for name, k, why in (
        ("hotorb", 6, "a body at 60% gpu sends out 6 rays"),
        ("hotmote", 2, "one at 10% sends out 2"),
    ):
        nodes[name]["k"] = k
        shared = set().union(*(c for other, c in claimed.items() if other != name))
        seen, free, miss = rays_at(t, nodes[name], cover | shared)
        r.check(
            seen == free and free >= k // 2,
            why,
            f"{seen} of the {free} not under a label or body"
            + (f"; missing {', '.join(miss)} at {nodes[name]['x']},{nodes[name]['y']}" if miss else ""),
        )
    for name, why in (("coolorb", "holding vram at 0% gpu: no rays"), ("coolmote", "not on the card: no rays")):
        nodes[name]["k"] = 6
        seen, _, _ = rays_at(t, nodes[name], cover)
        r.check(seen == 0, why, f"{seen} seen")

    r.check(
        "gpu "
        not in "".join(
            l for l in t.map_text().splitlines() if any(k in l for k in ("hotorb", "coolorb", "hotmote", "coolmote"))
        ),
        "gpu labels start off",
    )
    t.key("G", 0.8)
    m = t.map_text()
    line = lambda name: next((l for l in m.splitlines() if name in l), "")
    r.check("gpu 70%" in line("hotorb"), "G: Σ gpu in the label (60% + its mote's 10%)", line("hotorb").strip()[:60])
    r.check("gpu 0%" in line("coolorb"), "a process holding vram shows even at 0%", line("coolorb").strip()[:60])
    r.check("gpu" not in line("coolmote"), "one not on the card shows nothing", line("coolmote").strip()[:60])

    seen = []
    for _ in range(len("cpu mem gpu pid name kids".split())):
        t.key("f", 0.4)
        seen.append(t.status().split("sort ")[1].split()[0] if "sort " in t.status() else "?")
    r.check(any(s.startswith("gpu") for s in seen), "gpu is in the sort cycle", " ".join(seen))

    t.key("/", 0.3)
    t.key("hotorb\r", 1.0)
    panel = t.text(0, 14)
    r.check(
        "self  gpu  60.0%  vram   2.0G" in panel and "Σ     gpu  70.0%" in panel, "info panel: self and Σ gpu + vram"
    )
    t.key("esc", 0.3)
    t.key("?", 0.5)
    r.check("cpu / mem / gpu labels" in t.text() and "rays = own gpu" in t.text(), "help explains G and the rays")
r.done()
