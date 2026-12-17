"""everything that paints: the frame, HUD, info panels, status + key bars, routes and lightning"""

import collections
import curses
import itertools
import math
import time
import types
import zlib

from .config import (
    BIRTH_SECS,
    BOLT_FADE,
    BOLT_GROW,
    BOLT_MAX_PERIOD,
    BOLT_MIN_PERIOD,
    DEATH_SECS,
    DEBRIS,
    DISC_MIN,
    EASE_TAU,
    FOLLOW_ON_SELECT,
    FOLLOW_TAU,
    GPU_RAY_BRIGHT,
    GPU_RAY_MIN,
    HIST_LEN,
    HOT_CPU,
    LAN_KEEP,
    LAN_PING,
    LAN_PING_EVERY,
    LAN_SCAN_PORTS,
    LATENCY_RINGS,
    LOG_FADE,
    LOG_HISTORY,
    LOG_LINES,
    LOG_WIDTH,
    NCPU,
    NODECHAR,
    PAN_TAU,
    PANELS,
    PULSE_MAP,
    ROUTE_CHASE,
    SIGNALS,
    SORTS,
    SPACEMOD,
    SPARK,
    TICKER_MAX,
    TICKER_SECS,
    WAKE_MAX,
    WAKE_MIN,
    WAKE_PER,
)
from .data import human
from .draw import PIPE, C, arrow_glyph, build_shading, line_pts, path_glyphs, path_sides, put, route_pts
from .intel import distance_km, implausible_cc, place_of, reach_km, too_far
from .keymap import MOUSE, help_groups, label
from .lan import is_private_mac

LEGEND = [
    "size = memory   mote spin = cpu   pulse / wake = own cpu",
    "rays = own gpu use (more as it climbs, faint below 75%)",
    "○ zombie   gray = stopped   amber = stuck on disk",
    "✦ + ripple = just born   ✱ + debris = just died",
    "network: ✦ remote hosts (size = traffic), routes carry packets",
    "         △ = a device on your lan (dim = idle, ▲ = talking to you)",
    "         traffic = lightning along the route, from the sending end",
    "         arcs = local process <-> process",
    "colors:  structure / transmissions / creation / destruction /",
    "         local bodies / network bodies  (see *_COLOR in the config)",
]

CHASE_WAVE = 6
HUD_SHRINK_SECS = 10.0
GPU_RAYS = [(0, -1, "╷"), (0, 1, "╵"), (1, -1, "╱"), (-1, 1, "╱"), (-1, -1, "╲"), (1, 1, "╲")]


class RenderMixin:
    def track(self, ox, oy, R, step_mul, win=None, attr=None):
        win = win or self.scr
        h, w = win.getmaxyx()
        ymax = h - 2
        attr = C["struct"] if attr is None else attr
        add = win.addstr
        for dx, dy in self.circle(R, step_mul):
            y, x = round(oy + dy), round(ox + dx)
            if 0 <= y < ymax and 0 <= x < w:
                try:
                    add(y, x, "·", attr)
                except curses.error:
                    pass

    def draw(self):
        """one frame: camera, layout, then the map back to front, then the overlays on top"""
        s = self.scr
        h, w = s.getmaxyx()
        if h < 12 or w < 40:
            s.erase()
            put(s, 0, 0, "terminal too small, embiggen it")
            s.refresh()
            return
        self.ease_camera()
        self.ease_panels(w)
        self.box_bottom = 0
        self.cy = (h - 2) // 2 + round(self.pan_y)
        self.cx = self.mid_x(w) + round(self.pan_x)
        self.map_w = w - round(self.map_left)
        f = self.layout_frame(h, w)
        self.follow_selection(f)
        self.draw_background(f)
        self.drop_lost_selection(f)
        f.si = self.sel_index()
        f.sel_node = f.nodes[f.si] if f.si is not None else None
        f.qmatch = set(self.matches) if self.query else set()
        f.order = sorted(
            range(len(f.nodes)),
            key=lambda i: (
                f.nodes[i] is f.sel_node,
                self.is_hot(f.nodes[i]),
                -f.nodes[i].level,
                -(f.nodes[i].pid or 0),
            ),
        )
        if self._layout_dump and not self.netview:
            self.dump_nodes(f.nodes)
        self.draw_tracks(f)
        self.draw_tethers(f)
        self.draw_tails(f)
        self.draw_gpu_rays(f)
        self.draw_net(f)
        self.draw_bodies(f)
        self.draw_births(f)
        hop_hits = self.draw_hops(f)
        host_hits = self.draw_hosts(f)
        self.draw_ghosts(f)
        self.draw_leaks(f)
        self.set_hits(f, host_hits, hop_hits)
        self.draw_home(f)
        self.draw_divider(h)
        self.draw_overlays(f)
        s.refresh()

    def panels_w(self, w):
        """columns the left-hand panels take (PANELS = "left"), so the map centers in what's left:
        nothing while they're all switched off, and never more than a third of the screen"""
        shown = (self.show_info if self.sel is not None else self.show_hud) or self.show_logs
        if PANELS != "left" or not shown:
            return 0.0
        return float(min(LOG_WIDTH + 3, w // 3))

    def ease_panels(self, w):
        """the map's left edge glides when the panels come and go (nothing teleports)"""
        want = self.panels_w(w)
        if self.map_left is None or not self.dt:
            self.map_left = want
        else:
            self.map_left += (want - self.map_left) * (1 - math.exp(-self.dt / EASE_TAU))
            if abs(want - self.map_left) < 0.3:
                self.map_left = want

    def panel_inner(self, w):
        """how wide the left column's text runs: up to a gap before the divider"""
        return max(10, int(self.panels_w(w)) - 3)

    def divider_x(self):
        """the column of the line down the panels' right edge (it rides map_left as that eases), or
        None while there's no room for it (corners mode, or the panels gliding off)"""
        if PANELS != "left" or self.map_left is None or self.map_left < 3:
            return None
        return round(self.map_left) - 1

    def draw_divider(self, h):
        """the left column is the panels' own: whatever of the map reached into it is wiped, and a
        line drawn down its edge. it rides map_left, so the column grows and shrinks with the glide"""
        x = self.divider_x()
        if x is not None:
            for y in range(h - 2):
                put(self.scr, y, 0, " " * x)
                put(self.scr, y, x, "│", C["dim"])

    def mid_x(self, w):
        """the map's center column: the middle of the screen, or of what the panels leave"""
        left = self.panels_w(w) if self.map_left is None else self.map_left
        return round(left + (w - left) / 2)

    def ease_camera(self):
        """selection changed? lock on to the new one, or glide home if it went away"""
        if not self.follow:
            self.locked = False
        if self.sel != self._last_sel:
            self.locked = False
            self.acquire_t = self.now
            if self.sel is not None:
                self.follow = self.follow or FOLLOW_ON_SELECT
            elif self.follow:
                self.follow = False
                self.recenter()
            self._last_sel = self.sel
        if not self.follow:
            k = 1 - math.exp(-self.dt / PAN_TAU) if self.dt else 1.0
            self.pan_x += (self.pan_tx - self.pan_x) * k
            self.pan_y += (self.pan_ty - self.pan_y) * k

    def layout_frame(self, h, w):
        """this frame's bodies, hosts and links, in a namespace the drawing steps share"""
        if self.netview:
            self.nodes = nodes = []
            self.lane_radii = []
            self.disc_target = 3.0
        else:
            self.nodes = nodes = self.layout(h, w)
        hosts, beams, bridges = self.net_layout(nodes, h, w) if self.net_active() else ([], {}, {})
        self.hosts = hosts
        return types.SimpleNamespace(h=h, w=w, nodes=nodes, hosts=hosts, beams=beams, bridges=bridges)

    def follow_selection(self, f):
        """tracking: positions relative to the system center don't depend on the camera, so read
        this frame's target, then aim the camera at it and slide the whole frame to match"""
        if not self.follow:
            return
        h, w, cx, cy = f.h, f.w, self.cx, self.cy
        tn = next((n for n in f.nodes if self.sel_key(n) == self.sel), None)
        if tn is None and isinstance(self.sel, tuple) and self.sel[0] == "host":
            st = next((st for st in f.hosts if st["key"] == self.sel[1]), None)
            tn = types.SimpleNamespace(fx=st["fx"], fy=st["fy"]) if st else None
        if tn is None and isinstance(self.sel, tuple) and self.sel[0] == "hop":
            hn = self.hopnodes.get(self.sel[1])
            tn = types.SimpleNamespace(fx=hn["fx"], fy=hn["fy"]) if hn else None
        if tn is None:
            return
        rx, ry = tn.fx - cx, tn.fy - cy
        self.pan_tx, self.pan_ty = -rx, -ry
        if not self.locked and (
            (abs(self.pan_x + rx) < 1.0 and abs(self.pan_y + ry) < 1.0) or self.now - self.acquire_t > 0.6
        ):
            self.locked = True
        if self.locked:
            self.pan_x, self.pan_y = -rx, -ry
        else:
            k = 1 - math.exp(-self.dt / FOLLOW_TAU) if self.dt else 1.0
            self.pan_x += (-rx - self.pan_x) * k
            self.pan_y += (-ry - self.pan_y) * k
        ncx, ncy = self.mid_x(w) + round(self.pan_x), (h - 2) // 2 + round(self.pan_y)
        dx, dy = ncx - cx, ncy - cy
        if dx or dy:
            for n in f.nodes:
                n.fx += dx
                n.fy += dy
                n.ox += dx
                n.oy += dy
                n.x += dx
                n.y += dy
                n.lx += dx
            for st in f.hosts:
                st["fx"] += dx
                st["fy"] += dy
            for hn in self.hopnodes.values():
                hn["fx"] += dx
                hn["fy"] += dy
            self.cx, self.cy = ncx, ncy

    def draw_background(self, f):
        """the center disc, the lane tracks and the latency rings. they barely change frame to frame,
        so they live in an off-screen pad that's only rebuilt when they do; ncurses copies it over in C"""
        h, w, cx, cy = f.h, f.w, self.cx, self.cy
        if not f.nodes and not self.netview:
            self.disc_target = max(DISC_MIN, self.radius - 2.0)
        self.disc_r += (self.disc_target - self.disc_r) * self.alpha
        f.rings = tuple(round(self.latency_r(ms, h), 1) for ms in LATENCY_RINGS) if self.netview else ()
        bkey = (
            h,
            w,
            cy,
            cx,
            round(self.disc_r),
            self.show_rings,
            tuple(round(r, 1) for r in self.lane_radii),
            f.rings,
        )
        if bkey != self._bg_key:
            if self.bg is None or self.bg.getmaxyx() != (h, w):
                self.bg = curses.newpad(h, w)
            self.bg.erase()
            for y, x, ch in build_shading(cy, cx, round(self.disc_r), SPACEMOD):
                if 0 <= y < h - 2:
                    put(self.bg, y, x, ch, C["struct"] | curses.A_DIM)
            if self.show_rings:
                for lr in self.lane_radii:
                    self.track(cx, cy, lr, 0.5, self.bg)
            for r in f.rings:
                self.track(cx, cy, r, 0.14, self.bg, C["struct"] | curses.A_DIM)
            self._bg_key = bkey
        self.bg.overwrite(self.scr)

    def drop_lost_selection(self, f):
        """a selection that's no longer on screen clears - hosts and hops on a live route count"""
        if self.sel_index() is not None:
            return
        is_host = isinstance(self.sel, tuple) and self.sel[0] == "host"
        is_hop = isinstance(self.sel, tuple) and self.sel[0] == "hop"
        keep = (is_host and any(st["key"] == self.sel[1] for st in f.hosts)) or (
            is_hop and self.sel[1] in self.hopnodes and self.sel[1] in self.routes.get(self.sel[2], ())
        )
        if not keep:
            self.sel = None

    def proc_of(self, n):
        return self.s.procs.get(n.pid) if n.pid is not None else None

    def is_hot(self, n):
        p = self.proc_of(n)
        return bool(p and p.state not in "ZTt" and self.cpu_of(p) >= HOT_CPU)

    def base_attr(self, n):
        """a body's own color: its branch's, or its cpu heat in heat mode"""
        p = self.proc_of(n)
        if self.color_mode == "heat" and p:
            return self.heat_attr(self.cpu_of(p))
        return C["branch"][n.color]

    def style(self, n, f):
        """(glyph, attr) for a body this frame: size, state, pulse, search hit, birth, selection"""
        p = self.proc_of(n)
        attr = self.base_attr(n)
        if n.pid is None:
            ch = "◌" if n.char == NODECHAR else n.char
        else:
            ch = self.size_glyph(p) if n.char == NODECHAR else n.char
        if n.level > 1 and not n.has_motes and self.color_mode == "branch":
            attr |= curses.A_DIM
        if p is not None:
            if p.state == "Z":
                flick = (int(self.now * 7) + p.pid) % 9 == 0
                ch = "◌" if flick else "○"
                attr = C["dim"]
            elif p.state in "Tt":
                attr = C["white"] | curses.A_DIM
            elif self.is_d(p):
                beat = int(self.now * 3) % 2
                attr = C["named"]["yellow"] | (curses.A_BOLD if beat else curses.A_DIM)
            elif self.is_hot(n):
                if int(self.now * 2.5) % 2 and n.char == NODECHAR:
                    ch = PULSE_MAP.get(ch, ch)
                attr = (attr & ~curses.A_DIM) | curses.A_BOLD
            if n.pid in f.qmatch:
                attr |= curses.A_UNDERLINE | curses.A_BOLD
        if n.pid in self.births and self.now - self.births[n.pid] < BIRTH_SECS * 0.35 and n.char == NODECHAR:
            ch = "✦"
            attr = C["birth"] | curses.A_BOLD
        if n is f.sel_node:
            attr |= curses.A_BOLD | curses.A_REVERSE
        return ch, attr

    def named(self, n, f):
        """namedepth hides deep labels; the selected body and search hits always keep theirs"""
        return not self.namedepth or n.level <= self.namedepth or n is f.sel_node or n.pid in f.qmatch

    def draw_tracks(self, f):
        """a little ring track around every body that has motes (ring 1's lanes are in the pad)"""
        if self.show_rings:
            for n in f.nodes:
                if n.has_motes:
                    self.track(n.fx, n.fy, n.mR, 0.25)

    def draw_tethers(self, f):
        """dotted tethers from the center to ring 1 only - motes are held by their track"""
        cx, cy = self.cx, self.cy
        for n in f.nodes if self.show_tethers else ():
            if n.parent is not None:
                continue
            pts = list(line_pts(cx, cy, n.x, n.y))[1:-1]
            xmajor = abs(n.x - cx) >= abs(n.y - cy)
            for i, (x, y) in enumerate(pts):
                if xmajor and i % 2:
                    continue
                put(self.scr, y, x, ".", C["struct"])

    def draw_tails(self, f):
        """wakes, behind everything else on the body layer. motes only: an orb's cpu already
        shows as its pulse, and a wake sweeping round ring 1 cuts through its neighbours' systems"""
        for n in f.nodes:
            p = self.proc_of(n)
            if not p or n.level < 2 or n.char != NODECHAR or p.state in "ZTt" or p.cpu < WAKE_MIN:
                continue
            L = min(WAKE_MAX, max(1, int(p.cpu / WAKE_PER)))
            r = max(1.0, n.orad)
            step = math.degrees(0.9 / r)
            attr = self.base_attr(n)
            for i in range(1, L + 1):
                t = math.radians(n.adeg - n.dir * step * i)
                ch = "•" if i <= L * 0.25 else "∙" if i <= L * 0.6 else "·"
                put(
                    self.scr,
                    round(n.oy + r * math.sin(t)),
                    round(n.ox + r * math.cos(t) * SPACEMOD),
                    ch,
                    attr | (curses.A_DIM if i > L * 0.6 else 0),
                )

    def draw_gpu_rays(self, f):
        """a process busy on the card radiates - more rays as it climbs, faint until it's really
        working. up/down and the diagonals only: left and right are where labels sit"""
        for n in f.nodes:
            p = self.proc_of(n)
            if not p or n.char != NODECHAR or p.state in "ZTt" or p.gpu < GPU_RAY_MIN:
                continue
            k = 2 if p.gpu < 25 else 4 if p.gpu < 50 else 6
            attr = self.base_attr(n) | (0 if p.gpu >= GPU_RAY_BRIGHT else curses.A_DIM)
            x, y = round(n.x), round(n.y)
            for dx, dy, ch in GPU_RAYS[:k]:
                put(self.scr, y + dy, x + dx, ch, attr)

    def draw_net(self, f):
        """the network, under the bodies: latency ring labels, the route tree, beams to hosts and
        bridges between local bodies"""
        s, cx, cy, nodes, si = self.scr, self.cx, self.cy, f.nodes, f.si
        if self.netview:
            for ms, r in zip(LATENCY_RINGS, f.rings):
                lab = f"{ms}ms" if ms < 1000 else f"{ms // 1000}s"
                put(s, round(cy - r), cx - len(lab) // 2, lab, C["struct"])
        if not (self.netview and self.hopnodes):
            self.route_cells = {}
        if not self.net_active():
            return
        sel = self.sel_routes()
        spos = {st["key"]: (round(st["fx"]), round(st["fy"])) for st in f.hosts}
        if self.netview and self.hopnodes:
            hp = {ip: (round(hn["fx"]), round(hn["fy"])) for ip, hn in self.hopnodes.items()}
            trunk = self.net_trunk
            stub = [(cx, cy)] + [hp[i] for i in trunk]

            def chain_of(key):
                return [(cx, cy)] + [hp[i] for i in self.routes[key] if i not in trunk] + [spos.get(key, (cx, cy))]

            sel_route = set(zip(stub, stub[1:])) if sel and sel & set(self.routes) else set()
            for k in (sel or set()) & set(self.routes):
                chain = chain_of(k)
                sel_route |= set(zip(chain, chain[1:]))
            edges = collections.Counter()
            for key in self.routes:
                if key not in spos or (sel and key not in sel):
                    continue
                chain = chain_of(key)
                edges.update(zip(chain, chain[1:]))
            for e in zip(stub, stub[1:]):
                edges[e] = len(self.routes)
            weighed = []
            for (a_, b_), nroutes in edges.items():
                if sel:
                    weight = curses.A_BOLD if (a_, b_) in sel_route else curses.A_DIM
                else:
                    weight = curses.A_BOLD if nroutes > 1 else 0
                weighed.append(((a_, b_), weight))
            for (x, y), (ch, weight) in self.route_tree(tuple(sorted(weighed))).items():
                put(s, y, x, ch, C["struct"] | weight)
            if sel_route:
                rk = self.route_key()
                if rk in self.routes and rk in spos:
                    self.draw_chase([stub, chain_of(rk)])
        for (o, key), (tx, rx, _cnt) in f.beams.items():
            if key not in spos or (sel and key not in sel):
                continue
            x0, y0 = (cx, cy) if o is None else (nodes[o].x, nodes[o].y)
            if self.netview and key in self.routes:
                chain = chain_of(key)
                pts = []
                for a_, b_ in zip(chain, chain[1:]):
                    pts += route_pts(*a_, *b_)[1:]
                pts = pts[:-1]
                dim = sel is not None and key not in sel
                self.draw_path(pts, curses.A_DIM if dim else 0, tx, rx, full=False, stub=False, src=chain[0])
                continue
            hot_link = (si is not None and o == si) or (sel is not None and key in sel)
            dim = (si is not None or sel is not None) and not hot_link
            emph = curses.A_DIM if dim else (curses.A_BOLD if hot_link else 0)
            self.draw_link(x0, y0, *spos[key], emph, tx, rx, full=self.beams_full or hot_link)
        if self.netview and self.hopnodes and len(stub) > 1:
            tt = [v for (o, key), v in f.beams.items() if key in self.routes and (not sel or key in sel)]
            pts = []
            for a_, b_ in zip(stub, stub[1:]):
                pts += route_pts(*a_, *b_)[1:]
            self.draw_path(pts, 0, sum(v[0] for v in tt), sum(v[1] for v in tt), full=False, stub=False, src=stub[0])
        for (a_, b_), (tx, rx, _cnt) in f.bridges.items() if not sel else ():
            pa = (cx, cy) if a_ is None else (nodes[a_].x, nodes[a_].y)
            pb = (cx, cy) if b_ is None else (nodes[b_].x, nodes[b_].y)
            hot_link = si is not None and si in (a_, b_)
            dim = (si is not None or sel is not None) and not hot_link
            emph = curses.A_DIM if dim else curses.A_BOLD if hot_link else 0
            self.draw_link(*pa, *pb, emph, tx, rx, full=self.beams_full or hot_link, curved=True)

    def draw_chase(self, chains):
        """the route in play, brighter, with lights running outward from home along it: in each wave of
        CHASE_WAVE cells, two bright and bold, one bright, the rest the route's own blue. on a hop it's
        the route you walked in on; the hop's other routes stay plain, so you see both. the fork glyphs
        stay"""
        tree, hi = self.route_cells, C["struct_hi"]
        shift = self.now * ROUTE_CHASE
        for chain in chains:
            i = 0
            for a_, b_ in zip(chain, chain[1:]):
                for x, y in route_pts(*a_, *b_)[1:]:
                    i += 1
                    g = tree.get((x, y))
                    if g is None:
                        continue
                    k = (i - shift) % CHASE_WAVE
                    attr = hi | curses.A_BOLD if k < 2 else hi if k < 3 else C["struct"] | curses.A_BOLD
                    put(self.scr, y, x, g, attr)

    def route_tree(self, weighed):
        """{cell: (glyph, weight)} for the hop tree's edges ((a, b), weight). each cell collects the
        sides every route through it joins, so where routes meet or cross it's drawn as the fork it
        is (┬ ├ ┼...), in the heaviest weight passing through. rebuilt only when an edge moves"""
        if weighed == self._tree_key:
            return self.route_cells_w
        sides, heavy = {}, {}
        rank = {curses.A_DIM: 0, 0: 1, curses.A_BOLD: 2}
        for (a_, b_), weight in weighed:
            pts = route_pts(*a_, *b_)
            for cell, sd in path_sides(pts[1:-1], pts[0], pts[-1]).items():
                sides.setdefault(cell, set()).update(sd)
                if rank[weight] >= rank[heavy.get(cell, curses.A_DIM)]:
                    heavy[cell] = weight
        self.route_cells_w = {
            c: (PIPE.get(frozenset(sd), "─" if sd <= {"L", "R"} else "│"), heavy[c]) for c, sd in sides.items()
        }
        self.route_cells = {c: g for c, (g, _) in self.route_cells_w.items()}
        self._tree_key = weighed
        return self.route_cells_w

    def draw_bodies(self, f):
        """each body paints its label and glyph together, back to front. one in front covers whatever's
        behind it, padded with a space so the thing underneath gets a clean edge instead of mashing
        into the text on top"""
        s = self.scr
        for i in f.order:
            n = f.nodes[i]
            ch, attr = self.style(n, f)
            if self.named(n, f):
                put(s, n.y, n.lx - 1, " ")
                put(s, n.y, n.lx, n.label, attr)
                put(s, n.y, n.lx + len(n.label), " ")
            put(s, n.y, n.x, ch, attr)

    def draw_births(self, f):
        """two rings ripple outward from a newcomer, riding along as it drifts to its ring"""
        for n in f.nodes:
            t0 = self.births.get(n.pid) if n.pid is not None else None
            if t0 is None:
                continue
            age = (self.now - t0) / BIRTH_SECS
            for lag, ch in ((0.0, "∘"), (0.25, "·")):
                a = age - lag
                if not 0 < a < 1:
                    continue
                r = 0.6 + 2.6 * (a**0.7)
                fade = curses.A_BOLD if a < 0.4 else curses.A_DIM if a > 0.7 else 0
                for dx, dy in self.circle(r, 0.55):
                    put(self.scr, round(n.fy + dy), round(n.fx + dx), ch, C["birth"] | fade)

    def draw_hops(self, f):
        """hops: little waypoints in structure color. the shared ones (gateway, isp...) and the ones on
        whatever route is selected get labels, so the radar doesn't drown in router names.
        returns their click regions"""
        s = self.scr
        rk = self.route_key()
        sel_routes = self.sel_routes()
        sel_route_hops = {ip for k in (sel_routes or ()) for ip in self.routes.get(k, ())}
        sel_hop = self.sel[1] if isinstance(self.sel, tuple) and self.sel[0] == "hop" else None
        hits = []
        for ip, hn in self.hopnodes.items() if self.netview else ():
            if sel_routes and ip not in sel_route_hops:
                continue
            x, y = round(hn["fx"]), round(hn["fy"])
            on_sel = ip in sel_route_hops
            att = C["struct"] | (curses.A_BOLD if on_sel or hn["routes"] > 1 else 0)
            if ip == sel_hop:
                att |= curses.A_REVERSE | curses.A_BOLD
            ch = "✧" if self.now - hn["born"] < 0.8 else "◦"
            lab = hn["label"]
            lx = self.label_x(("hop", ip), x, len(lab), f.w)
            if hn["routes"] > 1 or hn["ttl"] <= 2 or on_sel:
                put(s, y, lx, lab, C["struct"] | (curses.A_REVERSE if ip == sel_hop else 0 if on_sel else curses.A_DIM))
            put(s, y, x, ch, att)
            route = (
                rk
                if ip in self.routes.get(rk, ())
                else next((k for k, pth in sorted(self.routes.items()) if ip in pth), None)
            )
            if route:
                hits.append((y, min(x, lx) - 1, max(x, lx + len(lab)) + 1, ("hop", ip, route)))
        return hits

    def label_x(self, key, x, n, w):
        """where a network-view label of n cells starts: outward from home, unless that runs it behind
        the panels or off the screen while the other side fits. sticky: a turned label only turns back
        once outward fits with room to spare, so a rate ticking a digit longer can't flip it"""
        left = (self.divider_x() if self.divider_x() is not None else -1) + 1
        out = 1 if x >= self.cx else -1

        def fits(side, slack=0):
            lx = x + 2 if side > 0 else x - n - 1
            return lx - 1 - slack >= left and lx + n + 1 + slack <= w

        side = self.net_side.get(key, out)
        if side == out:
            if not fits(out) and fits(-out):
                side = -out
        elif fits(out, 3) or not fits(side):
            side = out
        self.net_side[key] = side
        return x + 2 if side > 0 else x - n - 1

    def draw_hosts(self, f):
        """hosts: fixed in place, twinkle when new, labels point outward. returns their click regions"""
        s = self.scr
        hits = []
        for st in f.hosts:
            x, y = round(st["fx"]), round(st["fy"])
            key = st["key"]
            attr = C["dim"] if key == "~more" else (C["localhost"] if key == "localhost" else C["host"])
            ch = st["glyph"]
            if self.now - st["born"] < 1.2:
                ch = "✧" if int(self.now * 6) % 2 else "✦"
            if st["tx"] + st["rx"] > (1 << 20):
                attr |= curses.A_BOLD
            if st.get("lan") and not st["conns"]:
                attr |= curses.A_DIM
            if self.sel == ("host", key):
                attr |= curses.A_REVERSE | curses.A_BOLD
            lx = self.label_x(("host", key), x, len(st["label"]), f.w)
            put(s, y, lx - 1, " ")
            put(s, y, lx, st["label"], attr)
            put(s, y, lx + len(st["label"]), " ")
            put(s, y, x, ch, attr)
            hits.append((y, min(x, lx) - 1, max(x, lx + len(st["label"])) + 1, ("host", key)))
        return hits

    def draw_ghosts(self, f):
        """death throes: a flash, then debris flying outward and fading, with a † name epitaph"""
        s = self.scr
        for g in self.ghosts:
            age = (self.now - g["t0"]) / DEATH_SECS
            gx, gy = self.cx + g["dx"], self.cy + g["dy"]
            if age < 0.6 and (not self.namedepth or g["level"] <= self.namedepth):
                tomb = f"† {g['name']}"
                put(s, round(gy), round(gx) + 2, tomb, C["death"] | (0 if age < 0.3 else curses.A_DIM))
            if age < 0.15:
                put(s, round(gy), round(gx), "✱", C["death"] | curses.A_BOLD)
                continue
            if age < 0.3:
                put(s, round(gy), round(gx), "*", C["death"])
            reach = 0.5 + 3.5 * (age**0.6)
            for k in range(DEBRIS):
                a = math.radians(g["seed"] + k * 360 / DEBRIS)
                px = gx + math.cos(a) * reach * SPACEMOD
                py = gy + math.sin(a) * reach
                ch = "ˣ" if age < 0.45 else "·" if age < 0.8 else "˙"
                attr = C["death"] | (curses.A_DIM if age > 0.55 else curses.A_BOLD)
                put(s, round(py), round(px), ch, attr)

    def draw_leaks(self, f):
        """leak banners ride above their body, on top of everything on the map"""
        beat = int(self.now * 2.5) % 2
        for n in f.nodes:
            if n.pid in self.s.leaking and self.s.loud(n.pid):
                ban = "!!! LEAK !!!"
                attr = C["red"] | curses.A_BOLD | (curses.A_REVERSE if beat else 0)
                put(self.scr, n.y - 1, n.x - len(ban) // 2, ban, attr)

    def set_hits(self, f, host_hits, hop_hits):
        """click regions in draw order; clicks search from the top down"""
        self.hits = []
        for i in f.order:
            n = f.nodes[i]
            if self.named(n, f):
                x0, x1 = min(n.x, n.lx), max(n.x, n.lx + len(n.label))
            else:
                x0 = x1 = n.x
            self.hits.append((n.y, x0 - 1, x1 + 1, i))
        self.hits += host_hits
        self.hits += hop_hits

    def draw_home(self, f):
        """the center: the focused process, or in the network view, home and its traffic"""
        s, cx, cy = self.scr, self.cx, self.cy
        if not self.netview:
            self.draw_center(s, cy, cx)
            return
        conns = [c for c in self.net.conns if c["kind"] != "listen"]
        rem = [c for c in conns if c["kind"] == "remote"]
        home = f" {self.who} "
        tot = f"↓{human(sum(c['rx'] for c in rem))}/s ↑{human(sum(c['tx'] for c in rem))}/s  {len(conns)} conns"
        put(s, cy, cx, "◉", C["center"])
        put(s, cy + 1, cx - len(home) // 2, home, C["center"])
        put(s, cy + 2, cx - len(tot) // 2, tot, C["dim"])

    def draw_overlays(self, f):
        """the info panel (or the system stats), the log pane, help, and the status + key rows"""
        h, w = f.h, f.w
        sel_host = next((st for st in f.hosts if ("host", st["key"]) == self.sel), None)
        sel_hop = self.hopnodes.get(self.sel[1]) if isinstance(self.sel, tuple) and self.sel[0] == "hop" else None
        if self.show_info and f.si is not None:
            self.draw_info(f.nodes[f.si])
        elif self.show_info and sel_host is not None:
            self.draw_host_info(sel_host)
        elif self.show_info and sel_hop is not None:
            self.draw_hop_info(sel_hop, self.sel[2])
        elif self.show_hud and self.sel is None:
            self.draw_hud(h, w)
        if self.show_logs and (self.logs.has or self.netview):
            self.draw_logs(h, w)
        else:
            self.pane_rect = None
        if self.show_help:
            self.draw_help(h, w)
        self.draw_status(h, w)

    def draw_center(self, s, cy, cx):
        put(s, cy, cx - 1, " O " if int(self.now) % 4 == 0 else " o ", C["center"])
        phrase = self.center_phrase()
        put(s, cy + 1, cx - len(phrase) // 2 - 1, f" {phrase} ", C["center"])
        fp = self.s.procs.get(self.focus)
        if fp:
            tot = f"Σ {fp.tcpu:.1f}%  {human(fp.trss)}  {fp.ndesc} procs"
            put(s, cy + 2, cx - len(tot) // 2, tot, C["dim"])
        if self.focus != self.root:
            put(s, cy + 3, cx - 4, "↑ rclick", C["dim"])

    def draw_box(self, y, x, lines, title=""):
        if y == 0 and x == 0:
            dx = self.divider_x()
            room = (dx - 1 if dx is not None else self.scr.getmaxyx()[1] - 1) - 4
            lines = self.fit_lines(lines, max(12, room))
            title = title if len(title) <= room - 2 else title[: max(1, room - 3)] + "…"
        wid = max(len(l) for l in lines) + 4
        if y == 0 and x == 0:
            self.box_bottom = len(lines) + 2
        put(self.scr, y, x, "╭" + ("─ " + title + " ").ljust(wid - 2, "─") + "╮", C["dim"])
        for i, l in enumerate(lines):
            put(self.scr, y + 1 + i, x, "│ " + l.ljust(wid - 4) + " │")
        put(self.scr, y + 1 + len(lines), x, "╰" + "─" * (wid - 2) + "╯", C["dim"])

    @staticmethod
    def fit_lines(lines, width):
        """lines no wider than width: a long one breaks where it has a two-space seam (the rest indented
        under it), and one with no seam left to break at ends in …"""
        out = []
        for line in lines:
            while len(line) > width:
                i = line.rfind("  ", 3, width + 1)
                if i < 0:
                    line = line[: width - 1] + "…"
                    break
                out.append(line[:i].rstrip())
                line = "  " + line[i:].lstrip()
            out.append(line)
        return out

    @staticmethod
    def spark(vals, lo=None, hi=None, width=24):
        vals = list(vals)[-width:]
        if not vals:
            return ""
        lo = min(vals) if lo is None else lo
        hi = max(vals) if hi is None else hi
        if hi - lo < 1e-9:
            return SPARK[0] * len(vals)
        return "".join(SPARK[min(7, int((v - lo) / (hi - lo) * 7.999))] for v in vals)

    def draw_info(self, n):
        if n.pid is None:
            lines = [f"{n.extra} more children of [{n.owner}]", "click / enter to expand"]
            self.draw_box(0, 0, lines, "overflow")
            return
        p = self.s.procs.get(n.pid)
        if not p:
            return
        d = self.s.details(n.pid)
        nk = len(self.s.children.get(n.pid, ()))
        h = list(self.s.hist.get(n.pid, ()))[-HIST_LEN:]
        ci = 3 if self.rollup else 1
        mi = 4 if self.rollup else 2
        cpus = [x[ci] for x in h]
        mems = [x[mi] for x in h]
        sig = "Σ" if self.rollup else " "
        states = {
            "R": "running",
            "S": "sleeping",
            "D": "disk wait",
            "Z": "zombie",
            "T": "stopped",
            "t": "traced",
            "I": "idle",
            "X": "dead",
        }
        mem_kind = "pss" if p.pss else "rss"
        fds = d["nfd"] if d["nfd"] is not None else "?"
        lines = (
            [
                f"pid {p.pid:<8} ppid {p.ppid:<8} user {d['user']}",
                f"state {states.get(p.state, p.state):<10} thr {p.threads:<4} nice {p.nice:<3} fds {fds}",
                f"self  cpu {p.cpu:5.1f}%  {mem_kind} {p.mem:4.1f}% {human(p.rss):>6}",
                f"Σ     cpu {p.tcpu:5.1f}%  {mem_kind} {p.tmem:4.1f}% {human(p.trss):>6}",
            ]
            + (
                [
                    f"self  gpu {p.gpu:5.1f}%  vram {human(p.vram):>6}",
                    f"Σ     gpu {p.tgpu:5.1f}%  vram {human(p.tvram):>6}",
                ]
                if p.tvram or p.tgpu
                else []
            )
            + [
                f"{sig}cpu {self.spark(cpus, lo=0, hi=max(max(cpus, default=0), 1.0))}",
                f"{sig}mem {self.spark(mems)}  {human(min(mems, default=0))}..{human(max(mems, default=0))}",
                f"children {nk}   descendants {p.ndesc}",
            ]
        )
        if d["ports"]:
            lines.append("listen " + " ".join(d["ports"])[:40])
        elif d["ports"] is None and d["nfd"] is None:
            lines.append("listen ? (root)")
        if n.pid in self.s.leaking:
            grew, secs = self.s.leaking[n.pid]
            tag = "" if self.s.loud(n.pid) else "  (quiet)"
            lines.append(f"!!! LEAK  +{human(grew)} in {secs / 60:.1f}m{tag}")
        cmd = d["cmd"] or f"[{p.name}]"
        for i in range(0, min(len(cmd), 44 * 3), 44):
            lines.append(cmd[i : i + 44] + ("…" if i + 44 >= 44 * 3 and len(cmd) > 44 * 3 else ""))
        self.draw_box(0, 0, lines, p.name)

    def log_target(self):
        """(key, pids, header) for the log pane: the selected process (and, with Σ on, everything
        beneath it), or (None, ...) for the kernel tail"""
        pid = self.sel if isinstance(self.sel, int) else None
        p = self.s.procs.get(pid) if pid is not None else None
        if p is None:
            return None, [], "kernel"
        pids, stack = [], [pid]
        while stack and len(pids) < 64:
            q = stack.pop(0)
            pids.append(q)
            if self.rollup:
                stack.extend(self.s.children.get(q, ()))
        return (pid, self.rollup), pids, f"{p.name} [{pid}]" + (" Σ" if self.rollup and len(pids) > 1 else "")

    def host_name(self, ip):
        """what the network view calls this ip right now: a lan device's best name, else its rdns"""
        if self.lan.in_lan(ip):
            return self.lan.label_of(ip, self.net.name_of(ip))
        return self.net.name_of(ip) or ip

    def net_target(self):
        """(tags, header) for the network view's log: a selected host, hop or device, or everything"""
        sel = self.sel
        if isinstance(sel, tuple) and sel[0] == "host":
            st = next((st for st in self.hosts if st["key"] == sel[1]), None)
            return {sel[1], *(st["ips"] if st else ())}, (st.get("name") if st else None) or sel[1]
        if isinstance(sel, tuple) and sel[0] == "hop":
            return {sel[1]}, f"hop {sel[1]}"
        return None, "network"

    def draw_logs(self, h, w):
        """the log pane, bottom-left (above the task stats in corners mode), in the same rows in both views: the kernel
        tail or the selected process's story, or in the network view what akasha watched happen on
        the network. in corners mode rows are kept for the task box (tasks, or the gateway + 3 interfaces)
        even when they're hidden, so the pane never moves when you select something or switch
        views. the oldest lines fade out at its top; hovering it widens it to show whole lines, and
        J (or a click) selects it: wide, and w/s / the wheel scroll back through its history"""
        if self.netview:
            tags, head = self.net_target()
            rows = self.netlog.lines(tags, self.logs.net_lines() if tags is None else (), name=self.host_name)
            items = [(ts, prio, msg) for ts, prio, msg, *_ in rows]
        else:
            key, pids, head = self.log_target()
            self.logs.watch(key, pids)
            _, rows = self.logs.lines(key, pids, LOG_HISTORY)
            multi = len(pids) > 1
            items = []
            for ts, prio, msg, epid, comm, src in rows:
                who = (
                    "kernel: "
                    if src == "kernel" and key is not None
                    else f"{comm or '?'}[{epid}] "
                    if multi and epid is not None and epid != key[0]
                    else ""
                )
                items.append((ts, prio, who + msg))
        today = time.strftime("%Y%m%d")

        def when(ts):
            t = time.localtime(ts)
            return time.strftime("%H:%M:%S", t) if time.strftime("%Y%m%d", t) == today else time.strftime("%b %d  ", t)

        texts = [(f" {when(ts)} {msg}", prio) for ts, prio, msg in items]
        self.draw_pane(h, w, head, texts)

    def draw_pane(self, h, w, head, texts):
        n = LOG_LINES
        y0 = h - 2 - n - 1 if PANELS == "left" else h - 2 - 6 - n - 1
        top = max(self.box_bottom, 5)
        if y0 < top:
            n, y0 = n - (top - y0), top
        if n < 2:
            self.pane_rect = None
            return
        subject = (self.netview, head)
        if subject != self.log_subject:
            self.log_subject, self.log_back, self.log_anchor = subject, 0, None
        if self.log_back and self.log_anchor is not None:
            try:
                self.log_back = len(texts) - 1 - texts.index(self.log_anchor)
            except ValueError:
                pass
        self.log_max = max(0, len(texts) - n)
        self.log_back = max(0, min(self.log_back, self.log_max))
        end = len(texts) - self.log_back
        start = max(0, end - n)
        older = start > 0
        texts = texts[start:end]
        self.log_anchor = texts[-1] if self.log_back and texts else None
        if self.log_back:
            head = f"{head} · {self.log_back} newer"
        narrow = self.panel_inner(w) if PANELS == "left" else max(20, min(LOG_WIDTH, w // 2 - 2))
        r, m = self.pane_rect, self.mouse
        hover = bool(r and m and r[0] <= m[0] <= r[2] and m[1] in r[4])
        longest = max([len(t) + 1 for t, _ in texts] + [len(head) + 4])
        want = max(narrow, min(w - 2, longest)) if hover or self.log_focus else narrow
        cur = self.pane_w if self.pane_w is not None else want
        cur += (want - cur) * (1 - math.exp(-self.dt / 0.05)) if self.dt else want - cur
        if abs(want - cur) < 0.5:
            cur = want
        self.pane_w = cur
        width = int(round(cur))
        x0 = 1
        D = C["dim"]
        hattr = C["white"] if self.log_focus else D
        put(self.scr, y0, x0, f"─ {head} ".ljust(width, "─")[:width], hattr)
        dx = self.divider_x()
        if dx is not None and x0 + width < dx:
            put(self.scr, y0, x0 + width, "─" * (dx - x0 - width), hattr)
            put(self.scr, y0, dx, "┤", D)
        if not texts:
            texts = [(" (nothing logged)", 7)]
        pad = n - len(texts)
        fade, F = max(0, LOG_FADE), C.get("fade")
        drawn = {y0}
        for i in range(n):
            y = y0 + 1 + i
            if i < pad:
                continue
            drawn.add(y)
            txt, prio = texts[i - pad]
            if len(txt) > width:
                txt = txt[: width - 1] + "…"
            kind = "err" if prio <= 3 else "warn" if prio == 4 else "plain"
            attr = C["red"] | curses.A_BOLD if kind == "err" else curses.A_BOLD if kind == "warn" else D
            depth = fade - i
            if depth > 0 and older:
                if F:
                    steps = F[kind]
                    attr = steps[round((depth - 1) * (len(steps) - 1) / max(1, fade - 1))] | (
                        curses.A_BOLD if kind == "warn" else 0
                    )
                elif depth == fade:
                    attr = (C["red"] if kind == "err" else C["white"]) | curses.A_DIM
            put(self.scr, y, x0, txt.ljust(width), attr)
        self.pane_rect = (x0, y0, x0 + width - 1, y0 + n, frozenset(drawn))

    def hud_block(self, lines, y0, right=False, w=0, box=False, limit=None):
        """lines = [[(text, attr), ...], ...]; right=True aligns the block to the right edge. box: in a
        round-cornered frame like the info panel's (the corners layout), y0 being the frame's top row.
        limit: no row runs past this many columns (the left column's width)"""
        width = max((sum(len(t) for t, _ in ln) for ln in lines), default=0)
        if box:
            key = (y0 > 0, right, self.netview)
            was, since = self.hud_box_w.get(key, (0, self.now))
            if width >= was:
                self.hud_box_w[key] = (width, self.now)
            elif self.now - since < HUD_SHRINK_SECS:
                width = was
            else:
                self.hud_box_w[key] = (width, self.now)
            bx = w - width - 4 if right else 0
            put(self.scr, y0, bx, "╭" + "─" * (width + 2) + "╮", C["dim"])
            for i in range(len(lines)):
                put(self.scr, y0 + 1 + i, bx, "│" + " " * (width + 2) + "│", C["dim"])
            put(self.scr, y0 + 1 + len(lines), bx, "╰" + "─" * (width + 2) + "╯", C["dim"])
            y0, x0 = y0 + 1, bx + 2
        else:
            x0 = (w - 1 - width) if right else 1
        end = x0 + limit if limit is not None else None
        for i, ln in enumerate(lines):
            x = x0
            for t, a in ln:
                if end is not None and x + len(t) > end:
                    t = t[: max(0, end - x)]
                put(self.scr, y0 + i, x, t, a)
                x += len(t)

    def draw_hud(self, h, w):
        S = self.s.sys
        if not S:
            return
        D, B = C["dim"], curses.A_BOLD
        warn, bad = C["named"]["yellow"] | B, C["red"] | B
        hist = list(self.s.sys_hist)

        def rate(v):
            return f"{human(v)}/s"

        cpu = S["cpu"]
        side = PANELS == "left"
        width = self.panel_inner(w) if side else 48
        cores = "".join(SPARK[min(7, int(c / 100 * 7.999))] for c in S["cores"][: width - 6])
        l1, l5, l15 = S["load"]
        tl = [
            [
                ("cpu  ", D),
                (f"{cpu:5.1f}% ", bad if cpu > 90 else warn if cpu > 70 else B),
                (self.spark([x[0] for x in hist], lo=0, hi=100, width=20), C["named"]["cyan"]),
            ],
            [("cores ", D), (cores, C["named"]["green"])] if cores else [("", 0)],
            [
                ("load ", D),
                (f"{l1:.2f}", bad if l1 > NCPU else warn if l1 > NCPU * 0.7 else 0),
                (f" {l5:.2f} {l15:.2f}", D),
                ("  iowait ", D),
                (f"{S['iowait']:.1f}%", warn if S["iowait"] > 10 else 0),
            ],
        ]
        G = self.gpu.card if self.gpu.has else {}
        if "util" in G:
            g, temp = G["util"], G.get("temp")
            row = [
                ("gpu  ", D),
                (f"{g:5.1f}% ", bad if g > 90 else warn if g > 70 else B),
                (self.spark(list(self.gpu.hist), lo=0, hi=100, width=20), C["named"]["cyan"]),
            ]
            if "vram_used" in G:
                row += [("  vram ", D), (f"{human(G['vram_used'])}/{human(G['vram_total'])}", 0)]
            if temp is not None:
                row += [(f"  {temp}°C", bad if temp >= 87 else warn if temp >= 80 else 0)]
            if "power" in G:
                row += [(f"  {G['power']:.0f}W", D)]
            tl.append(row)

        tot, used = S["mem_total"], S["mem_used"]
        mp = used / tot * 100 if tot else 0
        tr = [
            [
                ("mem ", D),
                (f"{human(used)}/{human(tot)} ", B),
                (f"{mp:.0f}% ", bad if mp > 90 else warn if mp > 75 else 0),
                (self.spark([x[1] for x in hist], lo=0, hi=tot or None, width=16), C["named"]["magenta"]),
            ],
            [("avail ", D), (human(S["mem_avail"]), 0), ("  cache ", D), (human(S["cache"]), 0)],
            [
                ("swap ", D),
                (
                    f"{human(S['swap_used'])}/{human(S['swap_total'])}" if S["swap_total"] else "none",
                    warn if S["swap_used"] > (64 << 20) else 0,
                ),
            ],
        ]

        st = S["states"]
        z, t_, dd = st.get("Z", 0), st.get("T", 0) + st.get("t", 0), st.get("D", 0)
        bl = [
            [("procs ", D), (str(len(self.s.procs)), B), ("  threads ", D), (str(S["threads"]), 0)],
            [
                ("run ", D),
                (str(st.get("R", 0)), C["named"]["green"] | B),
                ("  sleep ", D),
                (str(st.get("S", 0)), 0),
                ("  idle ", D),
                (str(st.get("I", 0)), 0),
            ],
            [
                ("zombie ", D),
                (str(z), bad if z else 0),
                ("  stopped ", D),
                (str(t_), warn if t_ else 0),
                ("  disk-wait ", D),
                (str(dd), warn if dd else 0),
            ],
        ]
        if self.netview:
            gw = S.get("gw")
            gwif = gw[1] if gw else None
            ifs = sorted(
                ((k, v) for k, v in S.get("ifaces", {}).items() if k == gwif or v[0] + v[1] > 0),
                key=lambda kv: (kv[0] != gwif, -(kv[1][0] + kv[1][1])),
            )[:3]
            bl = [[("gw ", D), (gw[0] if gw else "none", B), (f"  via {gw[1]}" if gw else "", D)]]
            for name, (irx, itx) in ifs:
                bl.append(
                    [
                        (f"{name[:10]:<10} ", D),
                        ("↓ ", D),
                        (rate(irx), C["named"]["cyan"]),
                        ("  ↑ ", D),
                        (rate(itx), C["named"]["cyan"]),
                    ]
                )

        up = int(S["uptime"])
        dd_, hh, mm = up // 86400, up % 86400 // 3600, up % 3600 // 60
        uptxt = (f"{dd_}d " if dd_ else "") + f"{hh}h {mm}m"
        rx, tx = S["net"]
        rd, wr = S["disk"]
        br = [
            [("net ", D), ("↓ ", D), (rate(rx), C["named"]["cyan"]), ("  ↑ ", D), (rate(tx), C["named"]["cyan"])],
            [("disk ", D), ("r ", D), (rate(rd), C["named"]["yellow"]), ("  w ", D), (rate(wr), C["named"]["yellow"])],
            [("up ", D), (uptxt, 0)],
        ]
        if not side:
            self.hud_block(tl, 0, box=True)
            self.hud_block(tr, 0, right=True, w=w, box=True)
            self.hud_block(bl, h - 4 - len(bl), box=True)
            self.hud_block(br, h - 4 - len(br), right=True, w=w, box=True)
            self.box_bottom = len(tl) + 2
            return
        col = []
        for block in (tl, tr, br, bl):
            col += ([[("", 0)]] if col else []) + [r for row in block for r in self.wrap_row(row, width)]
        self.hud_block(col, 0, limit=width)
        self.box_bottom = len(col) + 1

    @staticmethod
    def wrap_row(row, width, indent=5):
        """a stats row too long for the column carries its later pieces onto an indented row below
        (pieces that start with two spaces are where it may break)"""
        rows, cur, n = [], [], 0
        for t, a in row:
            if cur and n + len(t) > width and t.startswith("  "):
                rows.append(cur)
                t = " " * indent + t.lstrip()
                cur, n = [], 0
            cur.append((t, a))
            n += len(t)
        return rows + [cur]

    def intel_lines(self, ip, rtt=None, name=None):
        """who's behind an address and where it is, for an info panel: asn and owner, place, the
        registry's record, shodan's view. hops with nothing better are placed by their name or
        their latency. asks for the details as it's shown"""
        I = self.intel
        if not I.on or ip is None:
            return []
        out = []
        public = I.eligible(ip)
        d = {}
        if public:
            if self._intel_sel[0] != ip:
                self._intel_sel = (ip, self.now)
            if self.now - self._intel_sel[1] >= 0.6:
                I.detail(ip)
            else:
                I.want(ip)
            d = I.info(ip)
        as_name = (d.get("as_name") or "").split(" - ", 1)[-1]
        if d.get("asn"):
            out.append(f"AS{d['asn']} {as_name}".strip())
        if d.get("owner") and d["owner"].lower() != as_name.lower():
            out.append(f"owner {d['owner']}")
        place = ", ".join(x for x in (d.get("city"), d.get("region"), d.get("cc")) if x)
        p = place_of(name)
        named = p["where"] if p else None
        home = getattr(self, "home_geo", None)
        if p and too_far(p, rtt, home):
            km = distance_km((p["lat"], p["lon"]), home[:2])
            out.append(f"its name says {p['city']} {p['region']}, but that's")
            out.append(f"  ~{km:,.0f} km away and it answers in {rtt:.1f}ms")
            named = None
        if d.get("city") and not too_far(d, rtt, home):
            out.append(f"in {place}")
        elif named:
            out.append(f"near {named} (by its name)" + (f", {d['cc']}" if d.get("cc") else ""))
        elif rtt is not None and implausible_cc(d.get("cc"), rtt, getattr(self, "home_cc", None)):
            out.append(f"registered in {d['cc']}, but within ~{reach_km(rtt)} km (by its {rtt:.1f}ms)")
        elif rtt is not None:
            out.append((f"in {place}, " if place else "") + f"within ~{reach_km(rtt)} km (by its {rtt:.1f}ms)")
        elif place:
            out.append(f"in {place}")
        net = d.get("range") or d.get("prefix")
        if net:
            since = (d.get("registered") or d.get("allocated") or "")[:4]
            bits = [net, d.get("net"), d.get("registry"), since]
            out.append("net " + "  ".join(b for b in bits if b))
        if d.get("abuse"):
            out.append(f"abuse {d['abuse']}")
        idb = d.get("idb")
        if idb == {}:
            out.append("shodan: nothing on record")
        elif idb:
            ports = " ".join(map(str, idb.get("ports", [])[:8])) + (" …" if len(idb.get("ports", [])) > 8 else "")
            bits = [f"ports {ports}"] if ports else []
            bits += [f"tags {', '.join(idb['tags'][:3])}"] if idb.get("tags") else []
            out.append("shodan: " + (" · ".join(bits) or "no open ports seen"))
            if idb.get("vulns"):
                vulns = idb["vulns"]
                out.append(f"  {len(vulns)} known cve{'s' if len(vulns) != 1 else ''}: " + " ".join(sorted(vulns)[:3]))
        if not public:
            out.append("private address: nothing to look up")
        elif d.get("pending"):
            out.append("looking up...")
        elif not I.online and not d.get("asn"):
            out.append("online lookups off (I)")
        return [line if len(line) <= 46 else line[:45] + "…" for line in out]

    def draw_hop_info(self, hn, route):
        ip = hn["ip"]
        name = self.net.name_of(ip)
        path = self.routes.get(route, [])
        pos = path.index(ip) + 1 if ip in path else "?"
        through = sorted(k for k, pth in self.routes.items() if ip in pth)
        lines = [
            (name or "(no reverse dns)")[:44],
            f"rtt {hn['rtt']:.1f}ms" if hn["rtt"] is not None else "rtt ?",
            f"hop {pos} of {len(path)} on the way to {route}"[:44],
            f"{len(through)} route{'s pass' if len(through) != 1 else ' passes'} through here:",
        ]
        lines += [f"  {k}"[:44] for k in through[:6]]
        if len(through) > 6:
            lines.append(f"  +{len(through) - 6} more")
        lines += self.intel_lines(ip, hn["rtt"], name)
        lines.append("↑ toward home   ↓ toward the host")
        self.draw_box(0, 0, lines, ip)

    def draw_host_info(self, st):
        P = self.s.procs
        key = st["key"]
        title = f"{st['folded']} more hosts" if key == "~more" else st.get("name") or key
        ips = sorted(st["ips"])
        rtt = st.get("rtt")
        lines = [
            f"conns {len(st['conns']):<4} ↓ {human(st['rx'])}/s   ↑ {human(st['tx'])}/s"
            + (f"   rtt {rtt:.1f}ms" if rtt is not None else ""),
            ("ips  " + ", ".join(ips))[:46] + ("…" if len(", ".join(ips)) > 41 else ""),
        ]
        if not st.get("lan") and key not in ("~more", "localhost"):
            ip = self.primary_ip(st)
            lines += self.intel_lines(ip, rtt, self.net.name_of(ip) if ip else None)
        sent = sum(c.get("sent", 0) for c in st["conns"])
        recvd = sum(c.get("recvd", 0) for c in st["conns"])
        retr = sum(c.get("retrans", 0) for c in st["conns"])
        if sent or recvd:
            lines.append(f"total ↓ {human(recvd)}  ↑ {human(sent)}   retrans {retr}")
        dev = self.lan.devices.get(st.get("lan")) if st.get("lan") else None
        if st.get("lan"):
            mac = (dev or {}).get("mac")
            lines.append(f"lan device   mac {mac or '?'}" + ("  (randomized)" if mac and is_private_mac(mac) else ""))
            for src, n in (
                ("mdns", (dev or {}).get("mdns")),
                ("netbios", (dev or {}).get("nb")),
                ("maker", (dev or {}).get("vendor")),
            ):
                if n:
                    lines.append(f"{src + ':':<9}{n}"[:46])
            if dev and dev["rtt"] is None and self.lan.has_ping and LAN_PING:
                lines.append("ping: no answer (some devices don't)")
            quiet = time.monotonic() - dev["seen"] if dev else 0
            if quiet > 2 * LAN_PING_EVERY:
                ago = f"{quiet / 60:.0f}m" if quiet >= 120 else f"{quiet:.0f}s"
                lines.append(f"last seen {ago} ago (kept {LAN_KEEP / 60:.0f}m)")
            if dev and dev["scan"] == "running":
                lines.append(f"ports: scanning top {LAN_SCAN_PORTS} (polite, ~30s)...")
            elif dev and dev["scan"] == "failed":
                lines.append("ports: scan failed")
            elif dev and dev["ports"] is not None:
                if not dev["ports"]:
                    lines.append(f"ports: none open in the top {LAN_SCAN_PORTS}")
                else:
                    lines.append(f"open ports ({len(dev['ports'])}):")
                    for port, proto, svc in dev["ports"][:12]:
                        lines.append(f"  {port:>5}/{proto}  {svc}")
            else:
                lines.append(f"O  scan its top {LAN_SCAN_PORTS} ports (asks first)")
        hops = st.get("hops")
        if hops:
            parts, quiet = [], 0
            for ip, _rtt in hops:
                if ip is None:
                    quiet += 1
                    continue
                if quiet:
                    parts.append(f"?×{quiet}")
                    quiet = 0
                nm = self.net.name_of(ip)
                parts.append((nm.split(".")[0] if nm else ip))
            if quiet:
                parts.append(f"?×{quiet}")
            path = " → ".join(parts)
            lines.append(f"path ({len(hops)} hops)")
            for i in range(0, min(len(path), 44 * 3), 44):
                lines.append("  " + path[i : i + 44])
        elif self.netview and self.net.trace_on and self.net.tracer and not st.get("lan"):
            lines.append("path: tracing..." if key not in ("~more", "localhost") else "")
        if not self.net.has_ss:
            lines.append("(install iproute2's ss for live rates)")
        conns = sorted(st["conns"], key=lambda c: -(c["tx"] + c["rx"]))
        for c in conns[:10]:
            p = P.get(c["pid"])
            who = f"{p.name if p else '?'}({c['pid']})"
            rate = f"↓{human(c['rx'])} ↑{human(c['tx'])}" if c["tx"] + c["rx"] >= 1 else c["state"].lower()
            lines.append(f"{who[:18]:<18} {c['proto']} :{c['rport']:<5} {rate}")
        if len(conns) > 10:
            lines.append(f"... +{len(conns) - 10} more")
        self.draw_box(0, 0, lines, title)

    def draw_help(self, h, w):
        """the ? screen, built from keymap.GROUPS (so it shows your own keys): the groups, then the
        legend, in as few side-by-side columns as fit above the status bar"""
        groups = [("mouse", MOUSE), *help_groups(), ("what you're seeing", [("", t) for t in LEGEND])]
        gap = 3

        def column(blocks):
            """[(text, key width)] for a run of groups: keys lined up within the column"""
            kw = max((len(k) for _, rows in blocks for k, _ in rows), default=0)
            out = []
            for title, rows in blocks:
                out += [("", 0)] if out else []
                out += [(title, -1)] if title else []
                out += [(f"{k:<{kw}}  {t}" if k else t, len(k) and kw) for k, t in rows]
            return out

        def layout(n):
            """the groups split, in order, into n columns as even in height as they come"""
            best = None
            for cut in itertools.combinations(range(1, len(groups)), n - 1):
                edges = (0, *cut, len(groups))
                cols = [column(groups[i:j]) for i, j in zip(edges, edges[1:])]
                if best is None or max(map(len, cols)) < max(map(len, best)):
                    best = cols
            return best

        room = h - 2 - 2
        cols = None
        for n in range(1, min(4, len(groups)) + 1):
            try_cols = layout(n)
            widths = [max(len(t) for t, _ in c) for c in try_cols]
            if cols is not None and sum(widths) + gap * (n - 1) + 4 > w:
                break
            cols = try_cols
            if max(map(len, cols)) <= room:
                break
        widths = [max(len(t) for t, _ in c) for c in cols]
        rows = max(map(len, cols))
        lines = [
            (" " * gap).join((c[i][0] if i < len(c) else "").ljust(cw) for c, cw in zip(cols, widths))
            for i in range(rows)
        ]
        wid = max(len(line) for line in lines) + 4
        y, x = max(0, (h - 2) // 2 - rows // 2 - 1), max(0, w // 2 - wid // 2)
        self.draw_box(y, x, lines, "controls")
        cx = x + 2
        for c, cw in zip(cols, widths):
            for i, (text, kw) in enumerate(c):
                if kw < 0:
                    put(self.scr, y + 1 + i, cx, text, curses.A_BOLD | curses.A_UNDERLINE)
                elif kw:
                    put(self.scr, y + 1 + i, cx, text[:kw].rstrip(), curses.A_BOLD)
            cx += cw + gap

    def draw_status(self, h, w):
        if self.prompt or self.sigmenu is not None:
            alarm = C["red"]
            if self.prompt and self.prompt.get("kind") == "net":
                txt, alarm = f" ? {self.prompt['text']}", 0
                keys = [("y", "go"), ("any key", "cancel")]
            elif self.prompt:
                pr = self.prompt
                txt = f" !! send {pr['signame']} to {pr['name']} ({pr['pid']})?"
                if pr["warn"]:
                    txt += f"   !! {pr['warn']}"
                keys = [("y", "do it"), ("any key", "cancel")]
            else:
                p = self.s.procs.get(self.sigmenu)
                txt = f" signal {p.name if p else '?'} ({self.sigmenu}):"
                keys = [(k, f"{name}") for k, name, _ in SIGNALS] + [("any key", "cancel")]
            put(self.scr, h - 2, 0, txt.ljust(w)[:w], alarm | curses.A_BOLD | curses.A_REVERSE)
            put(self.scr, h - 1, 0, " " * w)
            x = 1
            for k, d in keys:
                put(self.scr, h - 1, x, k, curses.A_BOLD)
                put(self.scr, h - 1, x + len(k) + 1, d, C["dim"])
                x += len(k) + len(d) + 3
            return
        arrow = "↓" if self.desc else "↑"
        segs = [
            "akasha",
            f"{len(self.s.procs)} procs",
            f"sort {SORTS[self.sort_i]}{arrow}{' Σ' if self.rollup else ' self'}",
            f"depth {self.depth}",
        ]
        flags = " ".join(
            f
            for f in (
                "⏸ paused" if self.paused else "",
                "" if self.spin else "⊘spin",
                f"×{self.speed:g}" if self.speed != 1 else "",
                f"lanes {self.lanes}" if self.lanes > 1 else "",
                "heat" if self.color_mode == "heat" else "",
                f"names≤{self.namedepth}" if self.namedepth else "",
                "pss" if self.s.use_pss else "",
            )
            if f
        )
        if flags:
            segs.append(flags)
        if self.netview:
            segs.append(f"◉ network view ×{self.net_zoom:.1f}")
        if self.net_active():
            conns = [c for c in self.net.conns if c["kind"] != "listen"]
            rem = [c for c in conns if c["kind"] == "remote"]
            tx = sum(c["tx"] for c in rem)
            rx = sum(c["rx"] for c in rem)
            loc = sum(c["tx"] for c in conns if c["kind"] == "local")
            nh = len([x for x in self.hosts if x["key"] not in ("~more", "localhost")])
            seg = f"net {len(conns)} conns {nh} hosts ↓{human(rx)}/s ↑{human(tx)}/s"
            if loc >= 1:
                seg += f" local {human(loc)}/s"
            if self.net.denied:
                seg += f" ({self.net.denied} procs hidden: root)"
            if not self.net.rdns:
                seg += " ips"
            segs.append(seg)
        if self.s.leaking:
            n_loud = sum(1 for k in self.s.leaking if self.s.loud(k))
            segs.append(f"!!! {len(self.s.leaking)} leaking" if n_loud else f"{len(self.s.leaking)} leaking (quiet)")
        if self.typing or self.query:
            hits = len(self.matches)
            seg = f"/{self.query}{'▏' if self.typing else ''}  {hits} match{'es' if hits != 1 else ''}"
            if self.matches and not self.typing:
                seg += f" ({self.match_i + 1}/{len(self.matches)})"
            segs.append(seg)
        elif self.msg and time.monotonic() - self.msg_t < 2.5:
            segs.append(self.msg)
        else:
            recent = [e for e in self.s.events if self.now - e[0] < TICKER_SECS and self.focus in e[4]][-TICKER_MAX:]
            if recent:
                segs.append(
                    "  ".join(f"{'+' if k == '+' else '−'}{name}({pid})" for _, k, pid, name, _a in reversed(recent))
                )
        left = " " + " │ ".join(segs) + " "
        p = self.s.procs.get(self.focus)
        right = f" focus {p.name if p else '?'} [{self.focus}] "
        if self.follow and self.sel is not None:
            if isinstance(self.sel, tuple) and self.sel[0] == "host":
                tname = self.sel[1] if self.sel[1] != "~more" else "more hosts"
            elif isinstance(self.sel, tuple) and self.sel[0] == "hop":
                hn = self.hopnodes.get(self.sel[1])
                tname = f"hop {hn['label'] if hn else self.sel[1]}"
            else:
                tp = self.s.procs.get(self.sel) if not isinstance(self.sel, tuple) else None
                tname = tp.name if tp else "overflow"
            right = f" ◎ tracking {tname} │" + right
        bar = left + " " * max(0, w - len(left) - len(right)) + right
        put(self.scr, h - 2, 0, bar[:w], curses.A_REVERSE)
        self.draw_keys(h, w)

    def draw_keys(self, h, w):
        """one-line shortcut guide, fills by priority; '? more' when it runs out of width"""
        k = label
        keys = [
            ("click", "select/dive"),
            ("rclick", "up"),
            (k("select_next"), "cycle"),
            (k("select_parent", "select_child"), "parent/child"),
            ("drag/" + k("pan_up", "pan_left", "pan_down", "pan_right"), "pan"),
            (k("track"), "track"),
            (k("center"), "center"),
            (k("zoom_out", "zoom_in"), "zoom"),
            (k("dive"), "dive"),
            (k("up_level"), "up"),
            (k("network"), "network"),
            (k("search"), "search"),
            (k("term"), "kill"),
            (k("signal"), "signal"),
            (k("nicer", "greedier"), "nice"),
            (k("ack"), "ack leak"),
            (k("sort"), "sort"),
            (k("order"), "order"),
            (k("rollup"), "self" if self.rollup else "Σtotal"),
            (k("colors"), "rainbow" if self.color_mode == "heat" else "heat"),
            (k("depth_more", "depth_less"), "depth"),
            (k("slower", "faster"), "speed"),
            (k("spin"), "spin" if self.spin else "resume"),
            (k("names"), "names"),
            (k("cpu_labels"), "cpu"),
            (k("mem_labels"), "mem"),
            (k("tracks"), "tracks"),
            (k("tethers"), "tethers"),
            (k("info"), "info"),
            (k("stats"), "stats"),
            (k("pause"), "unpause" if self.paused else "pause"),
            (k("resort"), "resort"),
            (k("root"), "root"),
        ]
        keys = [(key, d) for key, d in keys if key]
        tail_len = len(k("help") + " more") + 3 + len("q quit") + 2
        x, y = 1, h - 1
        put(self.scr, y, 0, " " * w)
        if self.typing:
            keys = [("type", "name or pid"), ("⏎", "jump"), ("bksp", "erase"), ("esc", "cancel")]
        elif self.log_focus:
            keys = [
                (k("pan_up", "pan_down", sep="/"), "scroll"),
                (k("pan_up_far", "pan_down_far", sep="/"), "page"),
                ("wheel", "scroll"),
                (k("log_focus") + "/esc", "done"),
            ] + keys
        elif self.query:
            keys = [(k("next_match"), "next"), (k("prev_match"), "prev"), ("esc", "clear search")] + keys
        all_fit = True
        for key, d in keys:
            seg = len(key) + len(d) + 3
            if x + seg + tail_len > w - 1:
                all_fit = False
                break
            put(self.scr, y, x, key, curses.A_BOLD)
            put(self.scr, y, x + len(key) + 1, d, C["dim"])
            x += seg
        for key, d in ((k("help"), "help" if all_fit else "more"), ("q", "quit")):
            put(self.scr, y, x, key, curses.A_BOLD)
            put(self.scr, y, x + len(key) + 1, d, C["dim"])
            x += len(key) + len(d) + 3

    def draw_link(self, x0, y0, x1, y1, attr, tx, rx, full=True, curved=False):
        """
        a route between two things. full = faint dotted line the whole way; quiet = just a short
        stub leaving the source so you can tell who it belongs to. either way, packets ride it with
        a fading trail: • inbound (far end -> source), ∙ outbound (source -> far end)
        """
        if curved:
            pts = self.arc_pts(x0, y0, x1, y1)
        elif self.netview:
            pts = route_pts(x0, y0, x1, y1)[1:-1]
        else:
            pts = list(line_pts(x0, y0, x1, y1))[1:-1]
        self.draw_path(pts, attr, tx, rx, full, src=(x0, y0), dst=(x1, y1))

    def draw_path(self, pts, attr, tx, rx, full=True, stub=True, src=None, dst=None):
        """dotted line (full) or stub along pts, plus packets riding it. src / dst: the points just
        before and after pts, so the bolt's glyphs turn with the route at its ends"""
        if not pts:
            return
        s = self.scr
        emph = attr
        line = C["struct"] | (curses.A_DIM if emph & curses.A_DIM else curses.A_BOLD if emph & curses.A_BOLD else 0)
        if full:
            for i, (x, y) in enumerate(pts):
                if i % 2 == 0:
                    put(s, y, x, "·", line)
        elif stub:
            x, y = pts[min(1, len(pts) - 1)]
            put(s, y, x, arrow_glyph(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]), line)
        pk = C["packet"] & ~curses.A_BOLD
        dimmed = bool(emph & curses.A_DIM)
        L = len(pts)
        glyphs = path_glyphs(pts, src, dst) if L > 1 or src or dst else ["·"]
        tree = getattr(self, "route_cells", {})
        glyphs = [tree.get(p, g) for p, g in zip(pts, glyphs)]
        seed = zlib.crc32(repr((pts[0], pts[-1])).encode())
        for rate, rev, off in ((rx, True, 0.0), (tx, False, 0.5)):
            if rate < 64:
                continue
            period = max(BOLT_MIN_PERIOD, min(BOLT_MAX_PERIOD, 4.0 / (1 + math.log10(1 + rate / 1024))))
            t = self.now + (seed % 1000) / 1000.0 * period + off * period
            n_flash, phase = divmod(t, period)
            slack = max(0.0, period - BOLT_GROW - BOLT_FADE)
            strike = ((int(n_flash) * 2654435761 + seed) % 1000) / 1000.0 * slack
            age = phase - strike
            if age < 0 or age > BOLT_GROW + BOLT_FADE:
                continue
            reach = L if age >= BOLT_GROW else max(1, int(L * age / BOLT_GROW))
            if age < BOLT_GROW + 0.08:
                tattr = curses.A_BOLD
            elif age < BOLT_GROW + BOLT_FADE * 0.45:
                tattr = 0
            else:
                tattr = curses.A_DIM
            if dimmed:
                tattr = curses.A_DIM
            crackle = age > BOLT_GROW + BOLT_FADE * 0.3
            for j in range(reach):
                i = L - 1 - j if rev else j
                if crackle and (i * 7 + int(n_flash) * 13 + seed) % 5 == 0:
                    continue
                x, y = pts[i]
                put(s, y, x, glyphs[i], pk | tattr)
