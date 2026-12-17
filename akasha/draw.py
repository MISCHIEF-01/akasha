"""drawing helpers: safe addstr, line/glyph helpers, shading, the color table"""

import curses
import functools
import math

from .config import BIRTH_COLOR, BODY_COLORS, DEATH_COLOR, HOST_COLOR, LOCALHOST_COLOR, PACKET_COLOR, STRUCT_COLOR


def put(win, y, x, s, attr=0):
    """addstr that doesn't explode at screen edges"""
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x >= w or not s:
        return
    if x < 0:
        s = s[-x:]
        x = 0
    s = s[: w - x]
    if y == h - 1 and x + len(s) >= w:
        s = s[: w - x - 1]
    if s:
        try:
            win.addstr(y, x, s, attr)
        except curses.error:
            pass


def line_pts(x0, y0, x1, y1):
    """bresenham"""
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx + dy
    while True:
        yield x0, y0
        if x0 == x1 and y0 == y1:
            return
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def seg_glyph(x0, y0, x1, y1):
    """line glyph for a segment by its on-screen angle; rows are about twice as tall as columns"""
    a = math.degrees(math.atan2(-(y1 - y0) * 2.0, x1 - x0)) % 180
    if a < 22.5 or a >= 157.5:
        return "─"
    if a < 67.5:
        return "╱"
    if a < 112.5:
        return "│"
    return "╲"


def arrow_glyph(dx, dy):
    """8-way arrow for a direction on screen (rows ~2x as tall as columns)"""
    a = math.degrees(math.atan2(-dy * 2.0, dx)) % 360
    return "→↗↑↖←↙↓↘"[int((a + 22.5) // 45) % 8]


def step_glyph(x, y, nx, ny):
    """glyph for one cell of a line, from its step to the next cell: shallow lines come out as
    clean staircases (─╲─╲) instead of doubled strokes (╲╲)"""
    dx, dy = nx - x, ny - y
    if dy == 0:
        return "─"
    if dx == 0:
        return "│"
    return "╲" if (dx > 0) == (dy > 0) else "╱"


PIPE = {
    frozenset("LR"): "─",
    frozenset("UD"): "│",
    frozenset("LD"): "╮",
    frozenset("LU"): "╯",
    frozenset("RD"): "╭",
    frozenset("RU"): "╰",
    frozenset("LRU"): "┴",
    frozenset("LRD"): "┬",
    frozenset("UDL"): "┤",
    frozenset("UDR"): "├",
    frozenset("LRUD"): "┼",
}


@functools.lru_cache(maxsize=4096)
def route_pts(x0, y0, x1, y1):
    """the cells of a route from one point to another, endpoints included, one 4-connected step at a
    time: a straight run, a 45° staircase (one row per two columns, which is 45° on screen), and
    another straight run. the staircase carries the diagonal, so the line only ever runs level,
    upright, or at 45° - never a ragged in-between angle"""
    sx, sy = (1 if x1 > x0 else -1), (1 if y1 > y0 else -1)
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    H, V = (sx, 0), (0, sy)
    if dx >= 2 * dy:
        stair, straight = [H, V, H] * dy, [H] * (dx - 2 * dy)
    else:
        n = dx // 2
        stair, straight = [H, V, H] * n + [H] * (dx - 2 * n), [V] * (dy - n)
    half = len(straight) // 2
    pts, x, y = [(x0, y0)], x0, y0
    for mx, my in straight[:half] + stair + straight[half:]:
        x, y = x + mx, y + my
        pts.append((x, y))
    return tuple(pts)


def pipe_glyph(prev, cur, nxt):
    """the glyph for cur on a path from prev to nxt. neighbours a diagonal step away (a plain
    bresenham line) fall back to step_glyph"""

    def side(a):
        d = (a[0] - cur[0], a[1] - cur[1])
        return {(-1, 0): "L", (1, 0): "R", (0, -1): "U", (0, 1): "D"}.get(d)

    a, b = side(prev), side(nxt)
    if a and b and a != b:
        return PIPE.get(frozenset(a + b), "─")
    return step_glyph(*cur, *nxt)


@functools.lru_cache(maxsize=4096)
def path_sides(pts, src, dst):
    """{cell: set of sides it joins} for the cells (a tuple) of a path running from src to dst"""
    out = {}
    for prev, cur, nxt in zip((src,) + pts[:-1], pts, pts[1:] + (dst,)):
        for a in (prev, nxt):
            d = (a[0] - cur[0], a[1] - cur[1])
            side = {(-1, 0): "L", (1, 0): "R", (0, -1): "U", (0, 1): "D"}.get(d)
            if side:
                out.setdefault(cur, set()).add(side)
    return out


def path_glyphs(pts, src=None, dst=None):
    """a glyph for each cell of a path; src / dst are the points just before and after it (the
    bodies it runs between), so its first and last cells turn the right way too"""
    return _path_glyphs(tuple(pts), src, dst)


@functools.lru_cache(maxsize=4096)
def _path_glyphs(pts, src, dst):
    out = []
    for i, p in enumerate(pts):
        prev = pts[i - 1] if i else src
        nxt = pts[i + 1] if i + 1 < len(pts) else dst
        if prev is None:
            prev = (2 * p[0] - nxt[0], 2 * p[1] - nxt[1]) if nxt else p
        if nxt is None:
            nxt = (2 * p[0] - prev[0], 2 * p[1] - prev[1])
        out.append(pipe_glyph(prev, p, nxt))
    return out


def build_shading(cy, cx, r, sm):
    """the red gradient disc from build_interior(), computed once instead of 2000 bc calls"""
    cells = []
    for y in range(cy - r, cy + r + 1):
        for x in range(int(cx - r * sm) - 1, int(cx + r * sm) + 2):
            dx = (x - cx) / sm
            dy = y - cy
            f = (dx * dx + dy * dy) / (r * r)
            if f < 0.5 or f >= 0.9:
                continue
            cells.append((y, x, "." if f < 0.7 else "#" if f < 0.8 else "░"))
    return cells


C = {}


def init_colors():
    C["branch"] = [0] * max(1, len(BODY_COLORS))
    C["red"] = C["center"] = C["dim"] = C["white"] = 0
    C["named"] = {k: 0 for k in ("green", "yellow", "blue", "magenta", "cyan", "white", "red")}
    C["struct"], C["packet"] = curses.A_DIM, curses.A_BOLD
    C["struct_hi"] = curses.A_BOLD
    C["birth"] = C["death"] = C["host"] = C["localhost"] = 0
    C["fade"] = None
    if not curses.has_colors():
        return
    curses.start_color()
    try:
        curses.use_default_colors()
        bg = -1
    except curses.error:
        bg = curses.COLOR_BLACK
    pal = [
        curses.COLOR_GREEN,
        curses.COLOR_YELLOW,
        curses.COLOR_BLUE,
        curses.COLOR_MAGENTA,
        curses.COLOR_CYAN,
        curses.COLOR_WHITE,
    ]
    for i, c in enumerate(pal):
        curses.init_pair(i + 1, c, bg)
    curses.init_pair(7, curses.COLOR_RED, bg)
    curses.init_pair(8, curses.COLOR_MAGENTA, bg)
    curses.init_pair(9, curses.COLOR_WHITE, bg)
    named0 = {"green": 1, "yellow": 2, "blue": 3, "magenta": 4, "cyan": 5, "white": 9, "red": 7}
    C["branch"] = [curses.color_pair(named0.get(c, 9)) for c in BODY_COLORS] or [curses.color_pair(9)]
    C["red"] = curses.color_pair(7)
    C["center"] = curses.color_pair(8) | curses.A_BOLD
    C["dim"] = curses.color_pair(9) | curses.A_DIM
    C["white"] = curses.color_pair(9)
    named = {"green": 1, "yellow": 2, "blue": 3, "magenta": 4, "cyan": 5, "white": 9, "red": 7}
    C["named"] = {k: curses.color_pair(v) for k, v in named.items()}
    C["struct"] = C["named"].get(STRUCT_COLOR, C["dim"])
    C["struct_hi"] = C["struct"] | curses.A_BOLD
    base = getattr(curses, "COLOR_" + STRUCT_COLOR.upper(), None)
    if base is not None and curses.COLORS >= 16 and STRUCT_COLOR != "white":
        curses.init_pair(10, base + 8, bg)
        C["struct_hi"] = curses.color_pair(10)
    C["packet"] = C["named"].get(PACKET_COLOR, 0) | curses.A_BOLD
    C["birth"] = C["named"].get(BIRTH_COLOR, 0)
    C["death"] = C["named"].get(DEATH_COLOR, C["red"])
    C["host"] = C["named"].get(HOST_COLOR, 0)
    C["localhost"] = C["named"].get(LOCALHOST_COLOR, 0)
    if curses.COLORS >= 256 and curses.COLOR_PAIRS >= 64:
        steps = {"plain": (243, 241, 239, 237), "warn": (248, 245, 242, 239), "err": (160, 124, 88, 52)}
        C["fade"] = {}
        for i, (kind, cols) in enumerate(steps.items()):
            C["fade"][kind] = []
            for j, col in enumerate(cols):
                curses.init_pair(40 + i * 4 + j, col, bg)
                C["fade"][kind].append(curses.color_pair(40 + i * 4 + j))


class Node:
    __slots__ = (
        "pid",
        "owner",
        "extra",
        "parent",
        "level",
        "akey",
        "color",
        "fx",
        "fy",
        "x",
        "y",
        "R",
        "mR",
        "char",
        "label",
        "lx",
        "has_motes",
        "ox",
        "oy",
        "orad",
        "adeg",
        "dir",
    )


def shortest(d):
    """wrap an angle delta into [-180, 180) so slots glide the short way round"""
    return (d + 180.0) % 360.0 - 180.0
