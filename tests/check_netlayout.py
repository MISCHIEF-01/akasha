"""network view route shape on a busy synthetic network: routes head outward (never back toward home
or back across themselves), and hosts/hops don't pile up. reads exact geometry via AKASHA_DEBUG_LAYOUT."""

import itertools
import json
import math
import os
import tempfile

from tui import FIXTURES, Report, Tui

TURN_MAX = 120.0
CROWD = 2.0
LABEL_CLASH_MAX = 0


def measure(doc):
    S, H, R = doc["hosts"], doc["hops"], doc["routes"]
    pos = {**H, **S}
    trunk = doc["trunk"]
    chains = [(["home"] + trunk, [(0.0, 0.0)] + [H[i] for i in trunk])] + [
        (["home"] + [i for i in p if i not in trunk] + [k], [(0.0, 0.0)] + [H[i] for i in p if i not in trunk] + [S[k]])
        for k, p in R.items()
    ]
    inward, turns = [], []
    for names, chain in chains:
        for i in range(1, len(chain)):
            r0, r1 = math.hypot(*chain[i - 1]), math.hypot(*chain[i])
            if r1 < r0 - 0.3:
                inward.append(f"{names[i - 1]}->{names[i]} ({r0:.1f}->{r1:.1f})")
        for i in range(1, len(chain) - 1):
            (ax, ay), (bx, by), (cx, cy) = chain[i - 1], chain[i], chain[i + 1]
            u, v = (bx - ax, by - ay), (cx - bx, cy - by)
            if math.hypot(*u) < 0.5 or math.hypot(*v) < 0.5:
                continue
            t = math.degrees(abs(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])))
            if t > TURN_MAX:
                turns.append(f"{names[i - 1]}>{names[i]}>{names[i + 1]} {t:.0f}°")
    crowd = sorted((math.dist(pos[a], pos[b]), a, b) for a, b in itertools.combinations(pos, 2))
    return inward, turns, crowd


def settle(t, path, secs=4.0):
    t.pump(secs)
    with open(path) as f:
        return json.load(f)


r = Report("network layout")
dump = os.path.join(tempfile.mkdtemp(), "layout.json")
with Tui(
    ["--no-splash"],
    cols=200,
    rows=55,
    script=os.path.join(FIXTURES, "fakenet.py"),
    env={"FAKENET": "big", "AKASHA_DEBUG_LAYOUT": dump},
) as t:
    t.pump(2)
    t.wheel(-1, n=5, wait=0.12)
    doc = settle(t, dump)
    r.check("network view" in t.status(), "in the network view")
    r.check(len(doc["routes"]) >= 14, "routes traced", f"{len(doc['routes'])} routes, {len(doc['hops'])} hops")
    inward, turns, crowd = measure(doc)
    r.check(not inward, "no route steps back toward home", "; ".join(inward[:4]) or "0")
    r.check(not turns, f"no route doubles back (turn > {TURN_MAX:.0f}° at a hop)", "; ".join(turns[:4]) or "0")
    close = [c for c in crowd if c[0] < CROWD - 0.01]
    r.check(
        not close,
        f"nothing within {CROWD:.0f} rows of another node",
        "; ".join(f"{a}/{b} {d:.1f}" for d, a, b in close[:4]) or f"closest {crowd[0][0]:.1f}",
    )
    B = doc["boxes"]
    clash = [
        (a[3], b[3]) for a, b in itertools.combinations(B, 2) if a[0] == b[0] and a[1] <= b[2] + 1 and b[1] <= a[2] + 1
    ]
    r.check(
        len(clash) <= LABEL_CLASH_MAX,
        "labels clear of each other on their rows",
        f"{len(clash)} of {len(B)}: " + "; ".join(f"{a}/{b}" for a, b in clash[:4]),
    )

    doc2 = settle(t, dump, 2.0)
    moved = max(math.dist(p, doc2["hosts"].get(k, p)) for k, p in doc["hosts"].items())
    r.check(moved < 0.5, "settled layout holds still", f"max drift {moved:.2f} rows")

    for _notch in range(4):
        doc = settle(t, dump, 2.5)
        R1, R10 = doc["rings"]["1"], doc["rings"]["10"]
        k = (R10 - R1) / (math.log10(11) - math.log10(2))
        off = []
        for key, (x, y) in doc["hosts"].items():
            ms = doc["rtt"].get(key)
            if ms is None:
                continue
            want = R1 + k * (math.log10(1 + ms) - math.log10(2))
            off.append((abs(math.hypot(x, y) - want), key, ms))
        worst = max(off)
        r.check(
            worst[0] <= 1.0,
            f"hosts sit on their latency at zoom {doc['zoom']:.2f}",
            f"worst {worst[1]} ({worst[2]:g}ms) {worst[0]:.1f} rows off; "
            f"{sum(1 for o in off if o[0] > 1.0)}/{len(off)} off by > 1 row",
        )
        inward, turns, _ = measure(doc)
        r.check(
            not inward and not turns,
            f"...and routes still only head outward at zoom {doc['zoom']:.2f}",
            "; ".join((inward + turns)[:4]) or "0",
        )
        t.wheel(-1, wait=0.12)
r.done()
