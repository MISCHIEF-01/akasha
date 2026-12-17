"""the intro: the loading art is one color - the structure color - with only the message inside it in
its own; then the root's disc materializes from the middle out, growing smoothly and never past its
own border (the one the map then draws), with none of the old explosion's shrapnel."""

import math

from tui import Report, Tui, fixture

from akasha.splash import SPLASH_ART, TITLE

ART_ROWS = len(SPLASH_ART.split("\n")) - 1

DISC = "#.░·"
SHRAPNEL = "◸◹◺◿◢◣◤◥▸▹▴▵▾▿◂◃ˣx"
SPACEMOD = 2.3

r = Report("splash")
with fixture("procs") as root, Tui(["--root", str(root)]) as t:
    art_ok = None
    title = None
    opening = []
    seen_last = False
    frames = []
    for _ in range(140):
        t.pump(0.03)
        lines = t.lines()
        y = next((i for i, l in enumerate(lines) if "constructing framework" in l), None)
        if art_ok is None and y is None:
            opening.append(sum(1 for l in lines if l.strip()))
        if y is not None and art_ok is None:
            x0 = lines[y].index("constructing framework")
            frame = [(x, yy, t.cell(x, yy)) for yy in range(y - 4, y + 5) for x in range(t.cols)
                     if lines[yy][x] not in " "]  # fmt: skip
            msg = {(x, y) for x in range(x0, x0 + len("constructing framework"))}
            others = {c.fg for x, yy, c in frame if (x, yy) not in msg}
            texts = {c.fg for x, yy, c in frame if (x, yy) in msg}
            art_ok = (others, texts)
            ends = [i for i, l in enumerate(lines) if TITLE[-1] in l]
            if ends:
                e = ends[0]
                rows = range(e - len(TITLE) + 1, e + 1)
                x0t = lines[e].index(TITLE[-1])
                whole = all(lines[yy][x0t : x0t + len(TITLE[k])] == TITLE[k] for k, yy in enumerate(rows))
                fgs = {t.cell(x, yy).fg for yy in rows for x in range(t.cols) if lines[yy][x] != " "}
                title = (whole, fgs, e < y - 1, x0t + max(map(len, TITLE)) <= t.cols)
        if any("finishing relational" in l for l in lines):
            seen_last = True
        if not seen_last or any("relational" in l or "MM" in l for l in lines):
            continue
        if "select/dive" in lines[t.rows - 1]:
            break
        cells = [(x, yy) for x, yy, c in t.cells(DISC, bottom=t.rows - 2) if c.fg == "blue"]
        if cells:
            frames.append(cells)
        if any(c.fg == "blue" for _, _, c in t.cells(SHRAPNEL, bottom=t.rows - 2)):
            frames.append("shrapnel")
    t.pump(1.5)
    final = [(x, yy) for x, yy, c in t.cells("#.░", bottom=t.rows - 2) if c.fg == "blue"]

others, texts = art_ok or (set(), set())
r.check(others == {"blue"}, "the art is all the structure color", str(others))
r.check(texts and "blue" not in texts, "...except the message inside it", str(texts))
whole, fgs, above, inside = title or (False, set(), False, False)
r.check(whole, "the AKASHA title is drawn whole above the box, once the text settles")
r.check(fgs == {"blue"}, "...in the structure color", str(fgs))
r.check(above and inside, "...above the message and inside the screen")
full = len(TITLE) + 1 + ART_ROWS
grown = [n for n in opening if n > 0]
steps = sorted({n for n in grown if 3 < n < full})
first_full = next((i for i, n in enumerate(grown) if n >= full), None)
r.check(bool(grown) and min(grown) <= 3, "the splash starts as the bar", str(grown[:6]))
r.check(len(steps) >= 4, "...then opens outward row by row", str(steps))
r.check(first_full is not None and all(b >= a - 1 for a, b in zip(grown[:first_full], grown[1:first_full + 1])),
        "...never closing back up on the way", str(grown))  # fmt: skip

with fixture("procs") as root, Tui(["--root", str(root)], cols=100) as t:
    narrow = None
    for _ in range(80):
        t.pump(0.03)
        lines = t.lines()
        if any("constructing framework" in l for l in lines):
            narrow = not any("AbmmmqMA" in l for l in lines)
            break
r.check(narrow is True, "too narrow for it (100 cols): no title, the box still draws", str(narrow))
r.check("shrapnel" not in frames, "no explosion: none of the old shrapnel glyphs")
cx = sum(x for x, _ in final) / max(len(final), 1)
cy = sum(y for _, y in final) / max(len(final), 1)


def reach(cells):
    return max((math.hypot((x - cx) / SPACEMOD, y - cy) for x, y in cells), default=0.0)


rim = reach(final)
grow = [len(f) for f in frames if f != "shrapnel"]
r.check(len(grow) >= 8, "the disc materializes over several frames", f"{len(grow)} frames")
r.check(max((reach(f) for f in frames if f != "shrapnel"), default=0) <= rim + 1.0,
        "never past the root's own border", f"rim {rim:.1f}")  # fmt: skip
r.check(all(b >= a * 0.8 for a, b in zip(grow, grow[1:])), "it grows smoothly (never shrinks back)", str(grow[:12]))
r.check(all(b - a <= max(grow) * 0.35 for a, b in zip(grow, grow[1:])), "...in steps, not a pop", str(grow[:12]))
r.done()
