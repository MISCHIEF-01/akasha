"""where everything goes: rings, lanes, mote budgets, sorting, hosts, the hop tree"""

import collections
import curses
import itertools
import math
import os
import zlib

from .config import (
    DISC_CLEAR,
    DISC_MIN,
    HEAT,
    HOP_GAP,
    HOST_MAX,
    HOST_TIERS,
    KEEP_SLACK,
    LABEL_ARC,
    LAN,
    LAN_NO_RTT_MS,
    LANE_SLACK,
    LATENCY_RINGS,
    LEAF_ARC,
    MAX_LANES,
    MOTE_FRAC,
    NETVIEW_HOSTS,
    NODECHAR,
    RING_GROW,
    SIZE_TIERS,
    SORTS,
    SPACEMOD,
    SYSTEM_MARGIN,
    TRACE_TARGETS,
)
from .data import human
from .draw import C, Node, shortest
from .intel import US_STATES, short_ip

TRUNK_ANGLE = math.radians(-140)


class LayoutMixin:
    def resort(self):
        """forget sticky order -> everything re-sorts and glides to new slots"""
        self.vis.clear()

    def cpu_of(self, p):
        return p.tcpu if self.rollup else p.cpu

    def rss_of(self, p):
        return p.trss if self.rollup else p.rss

    def gpu_of(self, p):
        return p.tgpu if self.rollup else p.gpu

    def vram_of(self, p):
        return p.tvram if self.rollup else p.vram

    def ranked_kids(self, pid):
        ks = [k for k in self.s.children.get(pid, ()) if k in self.s.procs and k != pid]
        mode = SORTS[self.sort_i]
        P, CH = self.s.procs, self.s.children
        key = {
            "cpu": lambda k: (self.cpu_of(P[k]), self.rss_of(P[k])),
            "mem": lambda k: (self.rss_of(P[k]), self.cpu_of(P[k])),
            "gpu": lambda k: (self.gpu_of(P[k]), self.vram_of(P[k]), self.cpu_of(P[k])),
            "pid": lambda k: k,
            "name": lambda k: P[k].name.lower(),
            "kids": lambda k: (len(CH.get(k, ())), P[k].cpu),
        }[mode]
        return sorted(ks, key=key, reverse=self.desc)

    def visible_kids(self, pid, limit):
        """
        Sort decides who gets in, not where they sit. Once a kid has a slot it
        keeps it (and its neighbours) until it dies or falls well out of the
        top `limit`. Newcomers fill in at the end. Changing sort/focus calls
        resort() for one deliberate, animated reshuffle.
        """
        ranked = self.ranked_kids(pid)
        rank = {k: i for i, k in enumerate(ranked)}
        prev = self.vis.get(pid)
        if prev is None:
            order = ranked[:limit]
        else:
            cutoff = max(limit + 1, int(limit * KEEP_SLACK))
            order = [k for k in prev if k in rank and rank[k] < cutoff][:limit]
            have = set(order)
            for k in ranked:
                if len(order) >= limit:
                    break
                if k not in have:
                    order.append(k)
        if self.pin in rank and self.pin not in order:
            if len(order) >= limit and order:
                order[-1] = self.pin
            else:
                order.append(self.pin)
        self.vis[pid] = order
        extra = len(ranked) - len(order)
        return order + ([("more", pid)] if extra else []), extra

    def label_for(self, p):
        sig = "Σ" if self.rollup and p.ndesc else ""
        parts = [p.name]
        if self.show_cpu:
            parts.append(f"{sig}{self.cpu_of(p):.1f}%")
        if self.show_mem:
            parts.append(f"{sig if not self.show_cpu else ''}{human(self.rss_of(p))}")
        if self.show_gpu and (self.vram_of(p) or self.gpu_of(p) >= 0.5):
            parts.append(f"gpu {self.gpu_of(p):.0f}%")
        if p.state == "Z":
            parts.append("[zombie]")
        elif p.state in "Tt":
            parts.append("[stopped]")
        elif self.is_d(p):
            parts.append("[D io]")
        if p.pid in self.s.leaking and not self.s.loud(p.pid):
            parts.append("[leak]")
        if p.pid in self.s.leak_below:
            parts.append("(!)")
        return " ".join(parts)

    def center_phrase(self):
        p = self.s.procs.get(self.focus)
        name = p.name if p else "?"
        if self.focus == self.root:
            return f"{name}  {self.who}"
        return f"{name} [{self.focus}]"

    def mote_radius(self, level):
        return max(2.0, self.radius * MOTE_FRAC * (0.55 ** (level - 2)))

    def mote_rot(self, level, pid):
        d = -1 if level % 2 == 0 else 1
        return d * self.mphase.get(pid, 0.0) + (pid * 47) % 360, d

    def size_glyph(self, p):
        m = self.rss_of(p)
        for lim, g in SIZE_TIERS:
            if m < lim:
                return g
        return SIZE_TIERS[-1][1]

    def heat_attr(self, cpu):
        for lim, name in HEAT:
            if cpu < lim:
                a = C["named"][name]
                return a | (curses.A_DIM if name == "blue" else curses.A_BOLD if name == "red" else 0)
        return C["red"]

    def is_d(self, p):
        return p.state == "D" and self.s.dstreak.get(p.pid, 0) >= 2

    def plan_ring(self, items, h, w):
        """
        Figure out how big ring 1 needs to be and how many lanes it gets.
        Each orb needs arc room for its mote ring; if one ring can't fit
        everyone on screen, orbs stagger across concentric lanes
        (slot i -> lane i % n) so angular neighbours are never in the same lane.
        Returns [(target_angle, lane_radius, mote_radius)] per item.
        """
        P, CH = self.s.procs, self.s.children
        want = self.mote_radius(2) if self.depth > 1 else 0.0
        if self.depth > 2:
            want *= 1 + 0.35 * (min(self.depth, 4) - 2)
        mr = []
        for k in items:
            has = (not isinstance(k, tuple)) and want and any(c in P for c in CH.get(k, ()))
            mr.append(want if has else 0.0)

        def rmax_for(m):
            r = min((h - 3) / 2 - m - 1, (self.map_w / 2 - 14) / SPACEMOD - m - 1)
            return max(float(self.radius), r)

        def arc(x, m):
            return (2 * m + 2.0 if x else LEAF_ARC) + LABEL_ARC

        cap = float(self.radius) * RING_GROW

        def fit(nl, m, slack=1.0, eager=False):
            tot = sum(arc(x, m) for x in mr) or 1.0
            gap = max(3.0, 2 * m + 1)
            r_in = max(float(self.radius), tot * slack / nl / (2 * math.pi))
            ok = r_in + (nl - 1) * gap <= rmax_for(m)
            if eager:
                ok = ok and r_in <= cap
            return ok, r_in, gap

        want_m = max(mr, default=0.0)
        ladder = [want_m * f for f in (1.0, 0.8, 0.65, 0.5)] if want_m else [0.0]
        ladder = [max(2.0, m) if want_m else 0.0 for m in ladder]
        choice, eager = None, False
        for n in range(1, MAX_LANES + 1):
            if fit(n, ladder[0], eager=True)[0]:
                choice, eager = (n, ladder[0]), True
                break
        for m in [] if choice else ladder:
            for n in range(1, MAX_LANES + 1):
                if fit(n, m)[0]:
                    choice = (n, m)
                    break
            if choice:
                break
        if choice is None:
            m = ladder[-1]
            gap = max(3.0, 2 * m + 1)
            room = rmax_for(m) - self.radius
            choice = (max(1, min(MAX_LANES, int(room // gap) + 1)), m)
        nl, m = choice
        if nl < self.lanes and self.lanes <= MAX_LANES and not fit(nl, m, LANE_SLACK, eager)[0]:
            nl = self.lanes
        _, r_in, gap = fit(nl, m)
        outer_ok = r_in + (nl - 1) * gap <= rmax_for(m)
        if not outer_ok:
            r_in = max(float(self.radius) * 0.7, rmax_for(m) - (nl - 1) * gap)
        needs = [arc(x, m) for x in mr]
        mr = [m if x else 0.0 for x in mr]
        total = sum(needs) or 1.0
        if r_in > self.ring_r or r_in < self.ring_r - 1.0:
            self.ring_r = r_in
        self.lanes = nl
        self.lane_radii = [self.ring_r + j * gap for j in range(nl)]

        out, acc, count = [], 0.0, len(items)
        for i, (need, m) in enumerate(zip(needs, mr)):
            ang = 360.0 * (acc + need / 2) / total
            acc += need
            lr = self.lane_radii[i % nl]
            if m:
                arc = 2 * math.pi * lr * nl / max(count, 1)
                m = min(m, 0.45 * arc)
                if nl > 1:
                    m = min(m, (gap - 1) / 2)
                m = max(2.0, m)
            out.append((ang, lr, m))
        reach = max((m for i, (_, _, m) in enumerate(out) if i % nl == 0), default=0.0)
        dcap = max(DISC_MIN, self.radius - 2.0)
        self.disc_target = max(DISC_MIN, min(dcap, self.ring_r - (reach or 1.0) - DISC_CLEAR))
        return out

    def layout(self, h, w):
        """
        BFS: ring 1 circles the center, every node's kids circle *that node*.
        Positions are eased every frame (slot angle + radius), so reorders and
        spawns glide instead of jumping.
        """
        P = self.s.procs
        nodes, seen = [], set()
        a = self.alpha
        queue = [
            (self.focus, None, self.depth, 1, float(self.cx), float(self.cy), float(self.radius), self.rot, 1, None)
        ]
        self.mote_parents = set()
        qi = 0
        while qi < len(queue):
            pid, pidx, dl, level, ox, oy, R, rot, rdir, color = queue[qi]
            qi += 1
            limit = self.layermax if level == 1 else self.childmax
            items, extra = self.visible_kids(pid, limit)
            if not items:
                continue
            if pidx is not None:
                nodes[pidx].has_motes = True
                self.mote_parents.add(pid)
            count = len(items)
            plan = self.plan_ring(items, h, w) if level == 1 else None
            sub_b = 0.0
            if level > 1:
                B = R
                deeper = dl > 1 and any(
                    not isinstance(k, tuple) and any(c in P for c in self.s.children.get(k, ())) for k in items
                )
                if deeper:
                    sn = math.sin(math.pi / max(count, 2))
                    R = max(1.0, B / (1 + sn))
                    sub_b = max(0.8, R * sn - SYSTEM_MARGIN)
                else:
                    R = max(1.0, B)
                nodes[pidx].mR = R
            if level == 1 and self.depth == 1:
                self.disc_target = max(DISC_MIN, min(self.radius - 2.0, self.ring_r - 1.0 - DISC_CLEAR))
            for i, key in enumerate(items):
                akey = (pid, key)
                seen.add(akey)
                if plan:
                    target, R, planned_mR = plan[i]
                else:
                    target = 360.0 * i / count
                st = self.anim.get(akey)
                if st is None:
                    st = self.anim[akey] = [target, 0.0]
                st[0] += shortest(target - st[0]) * a
                st[1] += (R - st[1]) * a
                kp = P.get(key) if not isinstance(key, tuple) else None
                if kp is not None and kp.state in "Tt":
                    fa = self.frozen.setdefault(akey, rot + st[0])
                    st[0] = fa - rot
                else:
                    self.frozen.pop(akey, None)
                ang = math.radians(rot + st[0])
                ca, sa = math.cos(ang), math.sin(ang)

                n = Node()
                n.akey = akey
                n.pid = key if not isinstance(key, tuple) else None
                n.owner, n.extra = pid, extra
                n.parent, n.level = pidx, level
                n.R = R
                n.color = (i % len(C["branch"])) if color is None else color
                n.fx = ox + st[1] * ca * SPACEMOD
                n.fy = oy + st[1] * sa
                n.ox, n.oy, n.orad, n.adeg, n.dir = ox, oy, st[1], rot + st[0], rdir
                n.has_motes = False
                n.mR = (planned_mR or self.mote_radius(2)) if plan else sub_b
                n.label = f"+{extra} more" if n.pid is None else self.label_for(P[n.pid])
                off = n.fx - self.cx
                side = self.side.get(akey, 1 if off >= 0 else -1)
                if off > 3:
                    side = 1
                elif off < -3:
                    side = -1
                self.side[akey] = side
                n.lx = side
                nodes.append(n)
                if n.pid is not None and dl > 1:
                    mrot, mdir = self.mote_rot(level + 1, n.pid)
                    queue.append((n.pid, len(nodes) - 1, dl - 1, level + 1, n.fx, n.fy, n.mR, mrot, mdir, n.color))

        for k in [k for k in self.anim if k not in seen]:
            del self.anim[k]
            self.side.pop(k, None)
            self.frozen.pop(k, None)

        maxy, maxx = h - 3, w - 1
        for n in nodes:
            x, y = round(n.fx), round(n.fy)
            n.char = NODECHAR
            if x < 0:
                x, n.char = 0, "←"
            elif x > maxx:
                x, n.char = maxx, "→"
            if y < 0:
                y, n.char = 0, "↑"
            elif y > maxy:
                y, n.char = maxy, "↓"
            n.x, n.y = x, y
            n.lx = x + 2 if n.lx > 0 else x - len(n.label) - 1

        return nodes

    def sel_key(self, n):
        return n.pid if n.pid is not None else ("more", n.owner)

    def sel_index(self):
        for i, n in enumerate(self.nodes):
            if self.sel_key(n) == self.sel:
                return i
        return None

    def circle(self, R, step_mul):
        """track point offsets for a radius, computed once and reused every frame"""
        key = (round(R * 4), step_mul)
        pts = self._circ.get(key)
        if pts is None:
            R = key[0] / 4
            steps = max(8, int(2 * math.pi * R * SPACEMOD * step_mul))
            pts = self._circ[key] = [
                (R * math.cos(2 * math.pi * i / steps) * SPACEMOD, R * math.sin(2 * math.pi * i / steps))
                for i in range(steps)
            ]
        return pts

    @property
    def netview(self):
        """zoomed far enough out that the map becomes about the network, not the processes"""
        return self._netview

    def route_key(self):
        """the host whose route is in play: a selected host, or the route a selected hop is on"""
        if isinstance(self.sel, tuple) and self.sel[0] == "host":
            return self.sel[1]
        if isinstance(self.sel, tuple) and self.sel[0] == "hop":
            return self.sel[2]
        return None

    def sel_routes(self):
        """every route in play: a selected host's own, or all the routes through a selected hop
        (so the gateway lights up all of them). None when nothing network-side is selected"""
        if isinstance(self.sel, tuple) and self.sel[0] == "host":
            return {self.sel[1]}
        if isinstance(self.sel, tuple) and self.sel[0] == "hop":
            return {k for k, path in self.routes.items() if self.sel[1] in path} or {self.sel[2]}
        return None

    def net_active(self):
        return self.net_on or self.netview

    def latency_r(self, ms, h):
        """ping time -> distance from home, log scale. LAN close, far datacenters far"""
        scale = self.net_zoom
        r0 = self.disc_r + 2
        room = min((h - 3) / 2 - 2, (self.map_w / 2 - 16) / SPACEMOD)
        top = max(r0 + 4, room * scale)
        return r0 + (top - r0) * math.log10(1 + max(0.0, ms)) / math.log10(1 + LATENCY_RINGS[-1])

    def scope_pids(self):
        """the focused process and everything beneath it"""
        out, stack, CH = set(), [self.focus], self.s.children
        while stack:
            p = stack.pop()
            if p in out:
                continue
            out.add(p)
            stack.extend(CH.get(p, ()))
        return out

    def net_layout(self, nodes, h, w):
        """hosts on an outer ring, beams from the nearest visible body, bridges between bodies"""
        P = self.s.procs
        vis = {n.pid: i for i, n in enumerate(nodes) if n.pid is not None}
        memo = {}

        def owner(pid):
            if pid in memo:
                return memo[pid]
            q, seen = pid, set()
            while q in P and q not in seen and q != self.focus:
                if q in vis:
                    break
                seen.add(q)
                q = P[q].ppid
            r = vis.get(q)
            memo[pid] = r
            return r

        hosts, beams, bridges = {}, {}, {}
        for c in self.net.conns:
            if c["kind"] == "listen":
                continue
            o = owner(c["pid"])
            if c["kind"] == "local" and c.get("peer") is not None:
                if c["pid"] < c["peer"]:
                    ob = owner(c["peer"])
                    if ob != o:
                        k = (o, ob) if (o or -1) < (ob or -1) else (ob, o)
                        b = bridges.setdefault(k, [0.0, 0.0, 0])
                        b[0] += c["tx"]
                        b[1] += c["rx"]
                        b[2] += 1
                continue
            key = self.net.host_key(c["rip"])
            st = hosts.setdefault(key, {"key": key, "ips": set(), "conns": [], "tx": 0.0, "rx": 0.0})
            st["ips"].add(c["rip"])
            st["conns"].append(c)
            st["tx"] += c["tx"]
            st["rx"] += c["rx"]
            b = beams.setdefault((o, key), [0.0, 0.0, 0])
            b[0] += c["tx"]
            b[1] += c["rx"]
            b[2] += 1

        if self.netview and LAN:
            for st in hosts.values():
                lan_ip = next((ip for ip in st["ips"] if self.lan.in_lan(ip)), None)
                if lan_ip:
                    st["lan"] = lan_ip
                    st["name"] = self.lan.label_of(lan_ip, self.net.name_of(lan_ip))
            have = {ip for st in hosts.values() for ip in st["ips"]}
            for ip in list(self.lan.devices):
                if ip in have or ip in self.hopnodes:
                    continue
                key = self.net.host_key(ip)
                st = hosts.setdefault(key, {"key": key, "ips": set(), "conns": [], "tx": 0.0, "rx": 0.0})
                st["ips"].add(ip)
                st["lan"] = ip
                st["name"] = self.lan.label_of(ip, self.net.name_of(ip))

        ranked = sorted(
            hosts.values(),
            key=lambda st: (st["key"] != "localhost", -(st["tx"] + st["rx"]), -len(st["conns"]), st["key"]),
        )
        cap = NETVIEW_HOSTS if self.netview else HOST_MAX
        if len(ranked) > cap:
            keep, fold = ranked[: cap - 1], ranked[cap - 1 :]
            more = {"key": "~more", "ips": set(), "conns": [], "tx": 0.0, "rx": 0.0, "folded": len(fold)}
            folded = {st["key"] for st in fold}
            for st in fold:
                more["ips"] |= st["ips"]
                more["conns"] += st["conns"]
                more["tx"] += st["tx"]
                more["rx"] += st["rx"]
            nb = {}
            for (o, key), v in beams.items():
                k2 = (o, "~more" if key in folded else key)
                acc = nb.setdefault(k2, [0.0, 0.0, 0])
                acc[0] += v[0]
                acc[1] += v[1]
                acc[2] += v[2]
            beams, ranked = nb, keep + [more]

        outer = max((n.orad + (n.mR or 0) for n in nodes if n.level == 1), default=float(self.radius)) + 3
        ry = max(outer, (h - 3) / 2 - 1)
        rx = max(outer * SPACEMOD, self.map_w / 2 - 18)
        want = sorted(((zlib.crc32(st["key"].encode()) % 3600) / 10.0, st["key"]) for st in ranked)
        sep = min(360.0 / max(len(want), 1), 8.0 if self.netview else 14.0)
        placed, last = {}, None
        for ang, key in want:
            if last is not None and ang - last < sep:
                ang = last + sep
            placed[key] = ang % 360
            last = ang
        for st in ranked:
            rtts = [c["rtt"] for c in st["conns"] if c.get("rtt") is not None]
            if st.get("lan") and self.lan.devices.get(st["lan"], {}).get("rtt") is not None:
                rtts.append(self.lan.devices[st["lan"]]["rtt"])
            st["rtt"] = min(rtts) if rtts else None
        if self.netview:
            target = self.net_tree(ranked, h)
        else:
            target = {
                st["key"]: (
                    math.cos(math.radians(placed[st["key"]])) * rx,
                    math.sin(math.radians(placed[st["key"]])) * ry,
                )
                for st in ranked
            }
            self.hopnodes, self.routes, self.net_trunk = {}, {}, []
        out = []
        now = self.now
        for st in ranked:
            key = st["key"]
            tdx, tdy = target[key]
            a = self.host_anim.get(key)
            if a is None:
                a = self.host_anim[key] = [placed[key], now, tdx, tdy]
            a[2] += (tdx - a[2]) * self.alpha
            a[3] += (tdy - a[3]) * self.alpha
            st["fx"] = self.cx + a[2]
            st["fy"] = self.cy + a[3]
            st["born"] = a[1]
            rate = st["tx"] + st["rx"]
            st["glyph"] = "∗" if key == "~more" else next(g for lim, g in HOST_TIERS if rate < lim)
            name = f"+{st['folded']} hosts" if key == "~more" else st.get("name") or key
            if ":" in name and not st.get("lan"):
                name = short_ip(name)
            st["label"] = name + (f" {human(rate)}/s" if rate >= 1 else f" ×{len(st['conns'])}" if st["conns"] else "")
            if st.get("lan"):
                st["glyph"] = "▲" if st["conns"] else "△"
            if self.netview and key != "~more":
                st["label"] += (
                    f" {st['rtt']:.0f}ms"
                    if st["rtt"] is not None and st["rtt"] >= 1
                    else f" {st['rtt']:.1f}ms"
                    if st["rtt"] is not None
                    else " ?ms"
                )
                ip = self.primary_ip(st)
                if ip:
                    self.intel.want(ip)
                    st["label"] = with_brief(
                        st["label"],
                        *self.intel.brief(ip, self.net.name_of(ip), st["rtt"], self.home_cc, self.home_geo),
                    )
            out.append(st)
        for k in [k for k in self.host_anim if k not in hosts and k != "~more"]:
            del self.host_anim[k]
        if self.netview and self._layout_dump:
            self.dump_layout(out)
        return out, beams, bridges

    def primary_ip(self, st):
        """the address a host's attribution is about: its first public one"""
        return next((ip for ip in sorted(st["ips"]) if self.intel.eligible(ip)), None)

    def net_tree(self, hosts, h):
        """
        the network view as one radial tree: home -> hops -> hosts. every route shares your gateway,
        most share your ISP, then they branch. each subtree gets a wedge of the circle sized by how
        many hosts it leads to, and everything in it stays inside that wedge, so a route only ever
        heads outward into its own slice: no doubling back, and busy branches get the room.
        distance from home is still latency, but each node sits at least HOP_GAP past its parent.
        sibling order is first-seen (sticky), so new hosts widen wedges rather than reshuffle them.
        returns {host key: (dx, dy)} targets; fills self.hopnodes / self.routes.
        """
        H, routes, host_par = {}, {}, {}
        self._h = h
        n = 0
        for st in hosts:
            host_par[("s", st["key"])] = "home"
            if st["key"] in ("~more", "localhost") or st.get("lan"):
                continue
            n += 1
            if n > TRACE_TARGETS:
                continue
            busiest = max(st["conns"], key=lambda c: c["tx"] + c["rx"])
            hops = self.net.trace_of(busiest["rip"])
            if not hops:
                continue
            path, ttl = [], 0
            for ip, rtt in hops:
                ttl += 1
                if ip is None or ip in st["ips"] or ip in path:
                    continue
                hn = H.setdefault(ip, {"ip": ip, "rtts": [], "routes": 0, "ttl": ttl, "parents": []})
                if rtt is not None:
                    hn["rtts"].append(rtt)
                hn["routes"] += 1
                hn["ttl"] = min(hn["ttl"], ttl)
                par = path[-1] if path else "home"
                if par not in hn["parents"]:
                    hn["parents"].append(par)
                path.append(ip)
            st["hops"] = hops
            if path:
                routes[st["key"]] = path
                host_par[("s", st["key"])] = path[-1]

        trunk = (
            sorted((ip for ip, hn in H.items() if hn["routes"] == len(routes)), key=lambda ip: H[ip]["ttl"])
            if len(routes) > 1
            else []
        )
        self.net_trunk = trunk

        seq = self.net_seq
        for k in list(H) + list(host_par):
            if k not in seq:
                seq[k] = max(seq.values(), default=-1) + 1
        for k in [k for k in seq if k not in H and k not in host_par]:
            del seq[k]

        par_of = {}
        for ip, hn in H.items():
            old = self.hop_parent.get(ip)
            par_of[ip] = (
                old if old in hn["parents"] else min(hn["parents"], key=lambda p: -1 if p == "home" else seq.get(p, 0))
            )
        for ip in [k for k in self.hop_parent if k not in H]:
            del self.hop_parent[ip]
        kids = collections.defaultdict(list)
        for ip, p in par_of.items():
            kids[p].append(ip)
        reached, stack = set(), ["home"]
        while True:
            while stack:
                q = stack.pop()
                if q not in reached:
                    reached.add(q)
                    stack.extend(kids.get(q, ()))
            lost = [ip for ip in H if ip not in reached]
            if not lost:
                break
            ip = min(lost, key=lambda k: (H[k]["ttl"], seq[k]))
            kids[par_of[ip]].remove(ip)
            par_of[ip] = "home"
            kids["home"].append(ip)
            stack = [ip]
        self.hop_parent.update(par_of)
        for key, p in host_par.items():
            kids[p].append(key)

        order = []
        stack = ["home"]
        while stack:
            q = stack.pop()
            order.append(q)
            kids[q].sort(key=lambda k: seq.get(k, 0))
            stack.extend(kids[q])
        lk = {q: list(v) for q, v in kids.items()}
        if trunk:
            lk["home"] = ["~trunk"] + [k for q in ["home"] + trunk for k in kids[q] if k not in trunk]
            for q in trunk:
                lk[q] = []
            lk["~trunk"] = []
        lan_sids = [("s", st["key"]) for st in hosts if st.get("lan")]
        if lan_sids:
            lk["home"] = [k for k in lk["home"] if k not in lan_sids]
            lk["home"].insert(1 if trunk else 0, "~lan")
            lk["~lan"] = sorted(lan_sids, key=lambda k: seq.get(k, 0))
        weight, lorder, stack = {}, [], ["home"]
        while stack:
            q = stack.pop()
            lorder.append(q)
            stack.extend(lk.get(q, ()))
        for q in reversed(lorder):
            ks = lk.get(q, ())
            weight[q] = sum(weight[k] for k in ks) if ks else 1.0 if q in host_par or q == "~trunk" else 0.5
        tot = weight["home"]
        top = TRUNK_ANGLE - (math.pi * weight["~trunk"] / tot if trunk else 0.0)
        ang, span = {"home": 0.0}, {}
        stack = [("home", top, top + 2 * math.pi)]
        while stack:
            q, a0, a1 = stack.pop()
            ang[q] = (a0 + a1) / 2
            span[q] = (a0, a1)
            ks = lk.get(q, ())
            per = (a1 - a0) / (sum(weight[k] for k in ks) or 1.0)
            for k in ks:
                stack.append((k, a0, a0 + per * weight[k]))
                a0 += per * weight[k]
        for q in trunk:
            ang[q] = ang["~trunk"]

        r0 = self.disc_r + 2
        rtt_of = {st["key"]: st["rtt"] for st in hosts}
        lan_of = {st["key"] for st in hosts if st.get("lan")}
        ring = {
            sid: self.latency_r(
                rtt_of[sid[1]] if rtt_of[sid[1]] is not None else LAN_NO_RTT_MS if sid[1] in lan_of else 300.0, h
            )
            for sid in host_par
        }
        for ip, hn in H.items():
            hn["rtt"] = min(hn["rtts"]) if hn["rtts"] else None
            ring[ip] = self.latency_r(hn["rtt"], h) if hn["rtt"] is not None else None
        rad = {"home": self.disc_r + 1.0}
        for i, ip in enumerate(trunk):
            rad[ip] = min(ring[ip] if ring[ip] is not None else r0 + HOP_GAP * (i + 1), r0 + HOP_GAP * (i + 1))
        drawn = lambda p: "home" if p in trunk else p
        ins = {ip: {drawn(p) for p in hn["parents"]} for ip, hn in H.items() if ip not in trunk}
        ins.update({sid: {drawn(p)} for sid, p in host_par.items()})
        outs = collections.defaultdict(set)
        for k, ps in ins.items():
            for p in ps:
                outs[p].add(k)
        topo, deg = [], {k: sum(1 for p in ps if p in ins) for k, ps in ins.items()}
        ready = [k for k, d in deg.items() if d == 0]
        while ready:
            k = ready.pop()
            topo.append(k)
            for c in outs.get(k, ()):
                deg[c] -= 1
                if deg[c] == 0:
                    ready.append(c)
        topo += [q for q in order if q in ins and q not in set(topo)]
        beyond = {sid: {} for sid in host_par}
        for k in reversed(topo):
            if k in host_par:
                continue
            b = beyond[k] = {}
            for c in outs.get(k, ()):
                if c in host_par:
                    b[c] = 1
                else:
                    for sid, n in beyond.get(c, {}).items():
                        b[sid] = min(b.get(sid, 99), n + 1)
        for k in topo:
            rp = max(rad.get(p, rad["home"]) for p in ins[k])
            if k in host_par:
                rad[k] = ring[k]
                continue
            gap, hi = HOP_GAP, float("inf")
            for sid, n in beyond[k].items():
                g = max(0.0, min(HOP_GAP, (ring[sid] - rp) / (n + 1)))
                gap = min(gap, g)
                hi = min(hi, ring[sid] - g * n)
            lo = rp + gap
            rad[k] = min(max(ring[k] if ring[k] is not None else lo, lo), max(hi, lo))

        drawn = {("s", st["key"]): len(st.get("label", "")) for st in self.hosts}
        drawn.update({ip: len(hn.get("label", "")) for ip, hn in self.hopnodes.items()})

        def width(q):
            if q in H:
                nm = self.net.name_of(q)
                return max(len((nm.split(".")[0] if nm else q)[:22]) + 8, drawn.get(q, 0))
            return max(len(names.get(q[1], q[1])) + 14, drawn.get(q, 0))

        labelled = [q for q in order[1:] if q not in H or H[q]["routes"] > 1 or H[q]["ttl"] <= 2]
        names = {st["key"]: st.get("name") or st["key"] for st in hosts}

        def nudge(q, n):
            a0, a1 = span.get(q, (ang[q], ang[q]))
            m = min(0.5 / max(rad[q], 1.0), (a1 - a0) / 4)
            ang[q] = min(max(ang[q] + n / max(rad[q], 1.0), a0 + m), a1 - m)

        sig = frozenset(labelled)
        if sig != self._push_sig:
            self._push_sig, self.label_push = sig, {}
        pushed = collections.Counter(self.label_push)

        def turned(q):
            x = math.cos(ang[q]) * rad[q]
            return q not in H and self.net_side.get(("host", q[1]), 1 if x >= 0 else -1) != (1 if x >= 0 else -1)

        def crowds(q):
            x, y = math.cos(ang[q]) * rad[q], math.sin(ang[q]) * rad[q]
            return any(
                math.hypot(x - math.cos(ang[k]) * rad[k], y - math.sin(ang[k]) * rad[k]) < HOP_GAP - 0.01
                for k in order[1:]
                if k != q and k in ang and k in rad
            )

        for q, k in pushed.items():
            before = ang[q]
            nudge(q, k)
            if crowds(q):
                ang[q] = before
        for _ in range(12):
            boxes = []
            for q in labelled:
                x = math.cos(ang[q]) * rad[q] * SPACEMOD
                y = round(math.sin(ang[q]) * rad[q])
                w = width(q)
                side = self.net_side.get(("hop", q) if q in H else ("host", q[1]), 1 if x >= 0 else -1)
                boxes.append((y, x - w - 2, x + 1, q) if side < 0 else (y, x - 1, x + w + 2, q))

            def away(q, other):
                d = 1 if math.sin(ang[q]) * rad[q] >= math.sin(ang[other]) * rad[other] else -1
                return d if math.cos(ang[q]) >= 0 else -d

            moved = False
            for a, b in itertools.combinations(boxes, 2):
                if not (a[0] == b[0] and a[1] < b[2] and b[1] < a[2]):
                    continue
                newer = (a[3] not in H, seq.get(a[3], 0)) > (b[3] not in H, seq.get(b[3], 0))
                q, other = (a[3], b[3]) if newer else (b[3], a[3])
                for p_, o_ in ((q, other), (other, q)):
                    if abs(pushed[p_]) >= 4 or (p_ is other and not turned(p_)):
                        continue
                    step, before = away(p_, o_), ang[p_]
                    nudge(p_, step)
                    if crowds(p_):
                        ang[p_] = before
                    if ang[p_] == before:
                        pushed[p_] = 4 * step
                        continue
                    pushed[p_] += step
                    moved = True
                    break
                if moved:
                    break
            if not moved:
                break
        self.label_push = {q: k for q, k in pushed.items() if k}

        near = sorted((min(hn["rtts"]), ip) for ip, hn in H.items() if hn["rtts"] and self.intel.country(ip))
        self.home_cc = self.intel.country(near[0][1]) if near else None
        located = sorted(
            (min(hn["rtts"]), loc["lat"], loc["lon"])
            for ip, hn in H.items()
            if hn["rtts"] and (loc := self.intel.locate(ip, self.net.name_of(ip)))
        )
        self.home_geo = (located[0][1], located[0][2], located[0][0]) if located else None
        brief = {
            ip: self.intel.brief(
                ip, self.net.name_of(ip), min(hn["rtts"]) if hn["rtts"] else None, self.home_cc, self.home_geo
            )
            for ip, hn in H.items()
        }

        def inherited(ip, field, seen=()):
            p = self.hop_parent.get(ip, "home")
            while p != "home" and p in brief and p not in seen:
                if brief[p][field]:
                    return brief[p][field]
                seen += (p,)
                p = self.hop_parent.get(p, "home")
            return None

        now = self.now
        for ip, hn in H.items():
            hn["r"] = rad[ip]
            tdx, tdy = math.cos(ang[ip]) * rad[ip] * SPACEMOD, math.sin(ang[ip]) * rad[ip]
            an = self.hop_anim.get(ip)
            if an is None:
                an = self.hop_anim[ip] = [0.0, 0.0, now]
            an[0] += (tdx - an[0]) * self.alpha
            an[1] += (tdy - an[1]) * self.alpha
            hn["fx"], hn["fy"], hn["born"] = self.cx + an[0], self.cy + an[1], an[2]
            name = self.net.name_of(ip)
            self.intel.want(ip)
            label = (name.split(".")[0] if name else short_ip(ip))[:22]
            label += f" {hn['rtt']:.1f}ms" if hn["rtt"] is not None else ""
            owner, place = brief[ip]
            above = inherited(ip, 1)
            bare = bool(place and len(place) == 2)
            same = place == above or (
                bare and above and (above.split()[-1] in (place, *US_CODES) or place == self.home_cc)
            )
            hn["label"] = with_brief(label, owner if owner != inherited(ip, 0) else None, None if same else place)
        for k in [k for k in self.hop_anim if k not in H]:
            del self.hop_anim[k]
        self.hopnodes, self.routes = H, routes
        return {k[1]: (math.cos(ang[k]) * rad[k] * SPACEMOD, math.sin(ang[k]) * rad[k]) for k in host_par}

    def dump_nodes(self, nodes):
        """AKASHA_DEBUG_LAYOUT=path in the process view: every body's screen cell, level and name"""
        import json

        P = self.s.procs
        doc = {
            "nodes": [
                {
                    "pid": n.pid,
                    "name": P[n.pid].name if n.pid in P else None,
                    "level": n.level,
                    "x": round(n.x),
                    "y": round(n.y),
                    "ox": n.ox,
                    "oy": n.oy,
                    "orad": n.orad,
                    "lx": n.lx,
                    "label": n.label,
                }
                for n in nodes
                if n.pid is not None
            ]
        }
        tmp = self._layout_dump + ".tmp"
        with open(tmp, "w") as f:
            json.dump(doc, f)
        os.replace(tmp, self._layout_dump)

    def dump_layout(self, hosts):
        """AKASHA_DEBUG_LAYOUT=path: the network view's geometry, relative to home, in row units"""
        import json

        rel = lambda n: [(n["fx"] - self.cx) / SPACEMOD, n["fy"] - self.cy]
        doc = {
            "hosts": {st["key"]: rel(st) for st in hosts},
            "hops": {ip: rel(hn) for ip, hn in self.hopnodes.items()},
            "routes": self.routes,
            "trunk": self.net_trunk,
            "zoom": self.net_zoom,
            "screen": {
                **{st["key"]: [round(st["fx"]), round(st["fy"])] for st in hosts},
                **{ip: [round(hn["fx"]), round(hn["fy"])] for ip, hn in self.hopnodes.items()},
            },
            "rings": {ms: self.latency_r(ms, self._h) for ms in LATENCY_RINGS},
            "rtt": {st["key"]: st["rtt"] for st in hosts},
            "labels": {
                **{st["key"]: st["label"] for st in hosts},
                **{ip: hn["label"] for ip, hn in self.hopnodes.items()},
            },
        }
        boxes = []
        for name, n, shown in [(st["key"], st, True) for st in hosts] + [
            (ip, hn, hn["routes"] > 1 or hn["ttl"] <= 2) for ip, hn in self.hopnodes.items()
        ]:
            x, y = round(n["fx"]), round(n["fy"])
            lx = x + 2 if x >= self.cx else x - len(n["label"]) - 1
            if shown:
                boxes.append([y, min(x, lx), max(x, lx + len(n["label"]) - 1), name])
        doc["boxes"] = boxes
        tmp = self._layout_dump + ".tmp"
        with open(tmp, "w") as f:
            json.dump(doc, f)
        os.replace(tmp, self._layout_dump)

    def arc_pts(self, x0, y0, x1, y1):
        """quadratic curve between two bodies, bowed away from the system center so local
        bridges swing around the disc instead of slicing through it"""
        cx, cy = self.cx, self.cy
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        vx, vy = (mx - cx) / SPACEMOD, my - cy
        d = math.hypot(vx, vy)
        if d < 0.5:
            vx, vy = -(y1 - y0), (x1 - x0) / SPACEMOD
            d = math.hypot(vx, vy) or 1.0
        chord = math.hypot((x1 - x0) / SPACEMOD, y1 - y0)
        bulge = max(3.0, 0.45 * chord)
        kx, ky = mx + vx / d * bulge * SPACEMOD, my + vy / d * bulge
        n = int(chord * SPACEMOD * 1.3) + 4
        out, last = [], None
        for i in range(1, n):
            t = i / n
            x = round((1 - t) ** 2 * x0 + 2 * (1 - t) * t * kx + t * t * x1)
            y = round((1 - t) ** 2 * y0 + 2 * (1 - t) * t * ky + t * t * y1)
            if (x, y) != last and (x, y) not in ((x0, y0), (x1, y1)):
                out.append((x, y))
                last = (x, y)
        return out

    def my_lineage(self):
        """akasha itself + every ancestor (shell, terminal, session...) - killing these hurts"""
        P, out, q = self.s.procs, set(), os.getpid()
        while q in P and q not in out:
            out.add(q)
            q = P[q].ppid
        return out


LABEL_MAX = 56


def with_brief(label, owner, place):
    """'be-36011-cs01 7.9ms' + 'Comcast', 'Denver CO' -> 'be-36011-cs01 7.9ms Comcast · Denver CO'"""
    for o, p in ((owner, place), (owner, None), (None, None)):
        out = label + (f" {o}" if o else "") + (f" · {p}" if p else "")
        if len(out) <= LABEL_MAX:
            return out
    return label


US_CODES = {code.upper() for code in US_STATES}
