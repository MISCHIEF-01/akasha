"""the intro: the loading art is one color - the structure color - with only the message inside it in
its own; then the root's disc materializes from the middle out, growing smoothly and never past its
own border (the one the map then draws), with none of the old explosion's shrapnel."""

import math

from tui import Report, Tui, fixture

DISC = "#.░·"
SHRAPNEL = "◸◹◺◿◢◣◤◥▸▹▴▵▾▿◂◃ˣx"
SPACEMOD = 2.3

r = Report("splash")
with fixture("procs") as root, Tui(["--root", str(root)]) as t:
    art_ok = None
    seen_last = False
    frames = []
    for _ in range(140):
        t.pump(0.03)
        lines = t.lines()
        y = next((i for i, l in enumerate(lines) if "constructing framework" in l), None)
        if y is not None and art_ok is None:
            x0 = lines[y].index("constructing framework")
            frame = [(x, yy, t.cell(x, yy)) for yy in range(y - 4, y + 5) for x in range(t.cols)
                     if lines[yy][x] not in " "]  # fmt: skip
            msg = {(x, y) for x in range(x0, x0 + len("constructing framework"))}
            others = {c.fg for x, yy, c in frame if (x, yy) not in msg}
            texts = {c.fg for x, yy, c in frame if (x, yy) in msg}
            art_ok = (others, texts)
        if any("finishing relational" in l for l in lines):
            seen_last = True
        if not seen_last or any("relational" in l for l in lines):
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
