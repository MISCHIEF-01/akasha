"""the intro: loading box, glitch text, then the root disc materializing where the map will draw it"""

import curses
import math
import random

from .config import DISC_CLEAR, DISC_MIN, SPACEMOD
from .draw import C, build_shading, put

SPLASH_ART = """\
◤  ◥  ◤  ◤   ─ ┅ ─ ─┄ ┄  ─   ˣ
◤  ◣  ◤
◣  ◤░░░░░░░░░░░░░░░░░░░░░░│░
◤╔ ▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒ ╗
 ║ {msg} ║
 ╚ ▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒ ◢
   ░│░░░░░░░░░░░░░░░░░░░░░◢  ◢
                       ◢  ◤  ◥
ˣ  ─ ┅ ─ ─┄ ┄  ─ ─  ◢  ◣  ◢  ◢"""


def splash(scr, app):
    """the loading box and its messages, then the root disc materializing. any key skips."""
    h, w = scr.getmaxyx()
    cy, cx = (h - 2) // 2, app.mid_x(w)

    def wait(sec):
        scr.refresh()
        scr.timeout(int(sec * 1000))
        return scr.getch() != -1

    def art(msg, glitch=0.0):
        """the frame in the structure color, and only the message inside it in its own"""
        scr.erase()
        lines = SPLASH_ART.format(msg=" " * len(msg)).split("\n")
        top = cy - len(lines) // 2
        for i, l in enumerate(lines):
            if glitch:
                l = "".join(c if (c == " " or random.random() > glitch) else random.choice("x░X?!") for c in l)
            put(scr, top + i, cx - 15, l, C["struct"])
        row = next(i for i, l in enumerate(SPLASH_ART.split("\n")) if "{msg}" in l)
        put(scr, top + row, cx - 15 + SPLASH_ART.split("\n")[row].index("{msg}"), msg, C["white"] | curses.A_BOLD)

    for wd in (1, 3, 5, 7, 11, 17, 21, 27, 29):
        rows = (
            ["║"] * 3
            if wd == 1
            else ["╔" + " " * (wd - 2) + "╗", "║" + "═" * (wd - 2) + "║", "╚" + " " * (wd - 2) + "╝"]
        )
        for i, r in enumerate(rows):
            put(scr, cy - 1 + i, cx - len(r) // 2, r, C["struct"])
        if wait(0.07):
            return
    if wait(0.6):
        return

    target = "initializing process dive"
    for k in range(6):
        keep = k / 5
        msg = "".join(c if (c == " " or random.random() < keep) else " " for c in target)
        art(msg, glitch=0.25 * (1 - keep))
        if wait(0.09):
            return

    for msg, work in (
        ("  constructing framework  ", None),
        ("     identifying init     ", None),
        ("finishing relational matrix", app.s.sample),
    ):
        art(msg[:25].center(25))
        if work:
            work()
        if wait(0.4):
            return

    r = app.radius
    disc = round(max(DISC_MIN, min(r - 2.0, r - (app.mote_radius(2) if app.depth > 1 else 1.0) - DISC_CLEAR)))
    app.disc_r = app.disc_target = float(disc)
    cells = [(math.hypot((x - cx) / SPACEMOD, y - cy), y, x, ch) for y, x, ch in build_shading(cy, cx, disc, SPACEMOD)]
    lo, hi = min((c[0] for c in cells), default=0.0), max((c[0] for c in cells), default=1.0)
    cells = [((d - lo) / max(hi - lo, 1e-6), y, x, ch) for d, y, x, ch in cells]
    attr = C["struct"] | curses.A_DIM
    edge = 0.12
    frames = 22
    for k in range(1, frames + 1):
        t = k / frames
        front = (1 - (1 - t) ** 3) * (1 + edge)
        scr.erase()
        for d, y, x, ch in cells:
            if d <= front - edge:
                put(scr, y, x, ch, attr)
            elif d <= front and (x + y + k) % 2:
                put(scr, y, x, "·", attr)
        if wait(0.035):
            return

    phrase = app.center_phrase()
    mid = len(phrase) // 2
    for k in range(mid + 1):
        sub = phrase[max(0, mid - k) : mid + k + 1]
        put(scr, cy + 1, cx - len(sub) // 2 - 2, f"|{sub}|", C["center"])
        if wait(0.04):
            return
    for frame in ("┤ {} ├", "─   {}   ─", "╴    {}    ╴", "       {}       "):
        s = frame.format(phrase)
        put(scr, cy + 1, cx - len(s) // 2 - 1, s, C["center"])
        if wait(0.08):
            return
    for dot, t in ((" . ", 0.3), (" o ", 0.1), (" O ", 0.05), (" o ", 0.1)):
        put(scr, cy, cx - 1, dot, C["center"])
        if wait(t):
            return
