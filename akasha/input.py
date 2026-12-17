"""keys, mouse, navigation, search, kill / renice"""

import curses
import errno
import math
import os
import signal
import time

from .config import (
    BEAMS_FULL,
    CHILDMAX,
    LAN,
    LAN_SCAN_PORTS,
    LAYERMAX,
    LOG_LINES,
    NET_ENTER_ZOOM,
    NET_EXIT_ZOOM,
    NET_ZOOM_MIN,
    NET_ZOOM_STEP,
    NETVIEW_AT,
    PAN_STEP,
    SIGNALS,
    SORTS,
    SPACEMOD,
)
from .keymap import TABLE


class InputMixin:
    def recenter(self):
        self.pan_tx = self.pan_ty = 0.0

    def dive(self, n):
        if n.pid is None:
            if n.level == 1:
                self.layermax += 8
            else:
                self.childmax += 4
            self.flash("expanded")
            return
        if not self.s.children.get(n.pid):
            self.flash(f"{n.label.split()[0]} has no kids")
            return
        self.focus = n.pid
        self.sel = None
        self.pin = None
        self.layermax, self.childmax = LAYERMAX, CHILDMAX
        self.resort()
        self.recenter()

    def go_up(self):
        if self.focus == self.root:
            self.flash("already at the top")
            return
        old = self.focus
        p = self.s.procs.get(self.focus)
        self.focus = p.ppid if p and p.ppid in self.s.procs else self.root
        self.sel = old
        self.pin = None
        self.layermax, self.childmax = LAYERMAX, CHILDMAX
        self.resort()
        self.recenter()

    def zoom(self, d):
        """process view zooms the rings; zoom out past NETVIEW_AT and the network view takes over,
        with a zoom range of its own (enter at 2x, zoom in past 8x to get back to the process view)"""
        if self._netview:
            if d > 0:
                if self.net_zoom * NET_ZOOM_STEP > NET_EXIT_ZOOM + 1e-9:
                    self._netview = False
                    self.radius = NETVIEW_AT + 1
                    if isinstance(self.sel, tuple) and self.sel[0] == "hop":
                        self.sel = None
                    self.flash("process view")
                else:
                    self.net_zoom *= NET_ZOOM_STEP
            else:
                self.net_zoom = max(NET_ZOOM_MIN, self.net_zoom / NET_ZOOM_STEP)
        elif d < 0 and self.radius - 1 <= NETVIEW_AT:
            self._netview = True
            self.net_zoom = NET_ENTER_ZOOM
            self._net_stale = True
            self.flash("network view - distance = ping time. tab: hosts  ↑↓: hops")
        else:
            self.radius = max(NETVIEW_AT + 1, self.radius + d)

    def ask_signal(self, pid, signame, signum):
        p = self.s.procs.get(pid)
        if p is None:
            self.flash("already gone")
            return
        if pid == 1:
            self.flash("not killing pid 1. absolutely not.")
            return
        warn = ""
        if pid == os.getpid():
            warn = "that's akasha itself"
        elif pid in self.my_lineage():
            warn = "akasha runs inside this - your terminal/session goes with it"
        elif p.ndesc:
            warn = f"{p.ndesc} descendant{'s' if p.ndesc != 1 else ''} may go down too"
        self.prompt = {"pid": pid, "name": p.name, "sig": signum, "signame": signame, "warn": warn}

    def ask_sweep(self):
        if not LAN:
            return self.flash("lan view is off (LAN = false in the config)")
        net, why = self.lan.sweep_target()
        if net is None:
            return self.flash(f"can't sweep: {why}")
        self.prompt = {
            "kind": "net",
            "run": self.lan.sweep,
            "started": f"sweeping {net}...",
            "text": f"sweep {net} for devices? nmap -sn probes each of its {net.num_addresses - 2} "
            f"addresses, then one netbios name query to each device that answers",
        }

    def ask_portscan(self):
        ip, name = None, None
        if isinstance(self.sel, tuple) and self.sel[0] == "host":
            st = next((s for s in self.hosts if s["key"] == self.sel[1]), None)
            ip, name = (st.get("lan"), st.get("name") or st["key"]) if st else (None, None)
        elif isinstance(self.sel, tuple) and self.sel[0] == "hop" and self.lan.in_lan(self.sel[1]):
            ip = name = self.sel[1]
        if not ip:
            return self.flash("select a device on your own network to scan (O only scans your lan)")
        if not self.lan.has_nmap:
            return self.flash("can't scan: nmap isn't installed")
        if (self.lan.devices.get(ip) or {}).get("scan") == "running":
            return self.flash(f"already scanning {ip}")
        who = name if name == ip else f"{name} ({ip})"
        self.prompt = {
            "kind": "net",
            "run": lambda: self.lan.scan(ip),
            "started": f"scanning {who}...",
            "text": f"scan {who}'s top {LAN_SCAN_PORTS} ports? nmap -T2: polite, about half a minute",
        }

    def send_signal(self):
        pr, self.prompt = self.prompt, None
        try:
            os.kill(pr["pid"], pr["sig"])
            self.flash(f"sent {pr['signame']} to {pr['name']} ({pr['pid']})")
        except ProcessLookupError:
            self.flash("already gone")
        except PermissionError:
            self.flash(f"can't signal {pr['name']}: not yours (need root)")

    def renice(self, pid, delta):
        p = self.s.procs.get(pid)
        if p is None:
            return
        new = max(-20, min(19, p.nice + delta))
        if new == p.nice:
            self.flash(f"nice already {new}")
            return
        try:
            tids = [int(t) for t in os.listdir(f"/proc/{pid}/task")]
        except OSError:
            tids = [pid]
        done, err = 0, None
        for tid in tids:
            try:
                os.setpriority(os.PRIO_PROCESS, tid, new)
                done += 1
            except OSError as e:
                err = e
        if done:
            p.nice = new
            self.flash(f"{p.name} nice {new}" + (f" ({done}/{len(tids)} threads)" if done < len(tids) else ""))
        elif err is not None and err.errno in (errno.EPERM, errno.EACCES):
            self.flash("need root to raise priority" if delta < 0 else f"can't renice {p.name}: not yours")
        else:
            self.flash("already gone")

    def find(self, q):
        q = q.strip().lower()
        if not q:
            return []
        P = self.s.procs
        hits = [pid for pid, p in P.items() if q in p.name.lower() or q == str(pid)]
        return sorted(hits, key=lambda k: -self.cpu_of(P[k]))

    def jump(self, pid):
        """select pid; if it isn't on screen, re-focus on its parent so it is"""
        P = self.s.procs
        if pid not in P:
            return
        if any(n.pid == pid for n in self.nodes):
            self.sel = pid
            return
        if pid == self.root or P[pid].ppid not in P:
            self.focus, self.sel = pid, None
        else:
            self.focus = P[pid].ppid
            self.sel = pid
        self.pin = pid
        self.resort()
        self.recenter()

    def handle_typing(self, ch):
        if ch == 27:
            self.typing, self.query, self.matches = False, "", []
        elif ch in (10, 13, curses.KEY_ENTER):
            self.typing = False
            self.matches = self.find(self.query)
            self.match_i = 0
            if self.matches:
                self.jump(self.matches[0])
            else:
                self.flash(f"nothing named '{self.query}'")
                self.query = ""
        elif ch in (curses.KEY_BACKSPACE, 127, 8):
            self.query = self.query[:-1]
            self.matches = self.find(self.query)
        elif 32 <= ch < 127:
            self.query += chr(ch)
            self.matches = self.find(self.query)
        return True

    def net_cycle(self, step):
        """tab / ← → in the network view: walk the hosts clockwise from the top"""
        order = sorted(
            self.hosts,
            key=lambda st: math.atan2((st["fx"] - self.cx) / SPACEMOD, -(st["fy"] - self.cy)) % (2 * math.pi),
        )
        keys = [st["key"] for st in order]
        if not keys:
            return
        cur = self.route_key()
        i = keys.index(cur) if cur in keys else (-1 if step > 0 else 0)
        self.sel = ("host", keys[(i + step) % len(keys)])

    def net_walk(self, step):
        """↓ outward along the selected route (toward the host), ↑ back toward home"""
        k = self.route_key()
        if k is None:
            self.net_cycle(1)
            return
        path = self.routes.get(k, [])
        stops = [("hop", ip, k) for ip in path] + [("host", k)]
        cur = self.sel if self.sel in stops else ("host", k)
        i = stops.index(cur) + step
        if i < 0:
            self.flash("next stop: home")
        elif i >= len(stops):
            self.flash(f"end of the line: {k}")
        else:
            self.sel = stops[i]

    def cycle(self, step):
        if not self.nodes:
            return
        i = self.sel_index()
        i = 0 if i is None else (i + step) % len(self.nodes)
        self.sel = self.sel_key(self.nodes[i])

    def handle_mouse(self):
        """one KEY_MOUSE can stand for several queued events (a press and its release arriving in one
        read): take them all, or every later event comes out one behind"""
        for _ in range(16):
            try:
                _, mx, my, _, b = curses.getmouse()
            except curses.error:
                return
            self.mouse_event(mx, my, b)

    def mouse_event(self, mx, my, b):
        if self._mlog:
            self._mlog.write(f"{time.time():.3f} x={mx} y={my} bstate={b:#x} drag={self.drag is not None}\n")
            self._mlog.flush()
        self.mouse = (mx, my)
        wheel_up = curses.BUTTON4_PRESSED
        wheel_dn = getattr(curses, "BUTTON5_PRESSED", 0x200000)
        if b & (wheel_up | wheel_dn) and self.over_pane(mx, my):
            self.scroll_log(3 if b & wheel_up else -3)
            return
        if b & wheel_up:
            self.zoom(+1)
            return
        if b & wheel_dn:
            self.zoom(-1)
            return
        if b & curses.BUTTON3_PRESSED:
            self.rpress = True
            return
        if b & (curses.BUTTON3_RELEASED | curses.BUTTON3_CLICKED):
            if self.rpress or b & curses.BUTTON3_CLICKED:
                self.go_up()
            self.rpress = False
            return
        if b & curses.BUTTON1_PRESSED:
            self.drag = (mx, my, self.pan_tx, self.pan_ty, False)
            return
        if b & curses.REPORT_MOUSE_POSITION:
            if self.drag:
                self._drag_to(mx, my)
            else:
                self.motion_only = True
            return
        if b & curses.BUTTON1_RELEASED:
            d, self.drag = self.drag, None
            if d is None:
                return
            moved = d[4] or abs(mx - d[0]) + abs(my - d[1]) >= 2
            if moved:
                self.drag = d
                self._drag_to(mx, my)
                self.drag = None
            else:
                self.click(d[0], d[1])
            return
        if b & curses.BUTTON1_CLICKED:
            self.click(mx, my)

    def _drag_to(self, mx, my):
        self.follow = False
        sx, sy, px, py, _ = self.drag
        self.drag = (sx, sy, px, py, True)
        self.pan_tx = self.pan_x = px + (mx - sx)
        self.pan_ty = self.pan_y = py + (my - sy)

    def over_pane(self, mx, my):
        r = self.pane_rect
        return bool(r and r[0] <= mx <= r[2] and my in r[4])

    def scroll_log(self, k):
        """k lines further back (k > 0) or toward the newest (k < 0)"""
        self.log_back = max(0, min(self.log_max, self.log_back + k))
        self.log_anchor = None

    def click(self, mx, my):
        if self.over_pane(mx, my):
            self.log_focus = True
            return
        self.log_focus = False
        dx = self.divider_x()
        if dx is not None and mx <= dx:
            return
        phrase = self.center_phrase()
        if abs(my - self.cy) <= 1 and abs(mx - self.cx) <= len(phrase) // 2 + 1:
            self.go_up()
            return
        for y, x0, x1, i in reversed(self.hits):
            if y == my and x0 <= mx <= x1:
                if isinstance(i, tuple):
                    self.sel = i
                    return
                n = self.nodes[i]
                if self.sel_key(n) == self.sel:
                    self.dive(n)
                else:
                    self.sel = self.sel_key(n)
                return
        self.sel = None

    def handle(self, ch):
        """one key (or mouse event). modal states answer first - typing a search, a y/n prompt, the
        signal menu - then the key's action from keymap.TABLE runs as key_<action>. returns False to quit"""
        passive = ch in (curses.KEY_MOUSE, curses.KEY_RESIZE)
        if self.typing and not passive:
            return self.handle_typing(ch)
        if self.prompt and not passive:
            self.answer_prompt(ch)
        elif self.sigmenu is not None and not passive:
            self.answer_sigmenu(ch)
        elif ch == curses.KEY_MOUSE:
            self.handle_mouse()
        elif ch == curses.KEY_RESIZE:
            curses.update_lines_cols()
        else:
            action = TABLE.get(ch)
            if action == "quit":
                return False
            if action in TOGGLES:
                self.toggle(action)
            elif action:
                getattr(self, "key_" + action)()
        return True

    def answer_prompt(self, ch):
        """y runs what the prompt asked about (a signal, a sweep, a scan); anything else cancels"""
        if ch in (ord("y"), ord("Y")) and self.prompt.get("kind") == "net":
            pr, self.prompt = self.prompt, None
            pr["run"]()
            self.flash(pr["started"])
        elif ch in (ord("y"), ord("Y")):
            self.send_signal()
        else:
            self.prompt = None
            self.flash("cancelled")

    def answer_sigmenu(self, ch):
        """K's menu: a signal's key asks to send it; anything else closes the menu"""
        pid, self.sigmenu = self.sigmenu, None
        for key, name, num in SIGNALS:
            if ch == ord(key):
                self.ask_signal(pid, name, num)
                break

    def selected_node(self):
        si = self.sel_index()
        return self.nodes[si] if si is not None else None

    def key_let_go(self):
        """esc never quits - too easy to fat-finger mid-search. it lets go of one thing at a time"""
        if self.log_focus:
            self.log_focus = False
        elif self.query:
            self.query, self.matches = "", []
        else:
            self.sel = None

    def key_search(self):
        self.typing, self.query, self.matches = True, "", []

    def key_next_match(self, step=1):
        if not self.query:
            return
        self.matches = self.find(self.query)
        if self.matches:
            self.match_i = (self.match_i + step) % len(self.matches)
            self.jump(self.matches[self.match_i])

    def key_prev_match(self):
        self.key_next_match(-1)

    def key_select_next(self):
        if self.netview:
            self.net_cycle(1)
        else:
            self.cycle(1)

    def key_select_prev(self):
        if self.netview:
            self.net_cycle(-1)
        else:
            self.cycle(-1)

    def key_select_parent(self):
        if self.netview:
            self.net_walk(-1)
            return
        n = self.selected_node()
        if n is not None and n.parent is not None:
            self.sel = self.sel_key(self.nodes[n.parent])
        else:
            self.go_up()

    def key_select_child(self):
        if self.netview:
            self.net_walk(1)
            return
        si = self.sel_index()
        if si is None:
            self.cycle(1)
            return
        for n in self.nodes:
            if n.parent == si:
                self.sel = self.sel_key(n)
                break

    def key_dive(self):
        n = self.selected_node()
        if n is not None:
            self.dive(n)

    def key_up_level(self):
        self.go_up()

    def key_root(self):
        self.focus, self.sel = self.root, None
        self.resort()
        self.recenter()

    def pan(self, dx, dy, far):
        if self.log_focus and dx == 0:
            self.scroll_log(dy * (max(1, LOG_LINES - 1) if far else 1))
            return
        self.follow = False
        mul = 3 if far else 1
        self.pan_tx += dx * PAN_STEP[0] * mul
        self.pan_ty += dy * PAN_STEP[1] * mul

    def key_pan_up(self):
        self.pan(0, 1, False)

    def key_pan_down(self):
        self.pan(0, -1, False)

    def key_pan_left(self):
        self.pan(1, 0, False)

    def key_pan_right(self):
        self.pan(-1, 0, False)

    def key_pan_up_far(self):
        self.pan(0, 1, True)

    def key_pan_down_far(self):
        self.pan(0, -1, True)

    def key_pan_left_far(self):
        self.pan(1, 0, True)

    def key_pan_right_far(self):
        self.pan(-1, 0, True)

    def key_page_up(self):
        if self.log_focus:
            self.scroll_log(max(1, LOG_LINES - 1))

    def key_page_down(self):
        if self.log_focus:
            self.scroll_log(-max(1, LOG_LINES - 1))

    def key_center(self):
        self.follow = False
        self.recenter()

    def key_track(self):
        if self.sel is None:
            self.flash("select something to track")
            return
        self.follow = not self.follow
        if not self.follow:
            self.recenter()
        self.flash("tracking" if self.follow else "tracking off")

    def key_zoom_in(self):
        self.zoom(+1)

    def key_zoom_out(self):
        self.zoom(-1)

    def key_depth_more(self):
        self.depth = min(6, self.depth + 1)

    def key_depth_less(self):
        self.depth = max(1, self.depth - 1)

    def key_ring_more(self):
        self.layermax += 4
        self.resort()

    def key_ring_less(self):
        self.layermax = max(4, self.layermax - 4)
        self.resort()

    def key_faster(self):
        self.speed = min(8, self.speed * 2)
        self.flash(f"speed ×{self.speed:g}")

    def key_slower(self):
        self.speed = max(0.125, self.speed / 2)
        self.flash(f"speed ×{self.speed:g}")

    def key_ack(self):
        n = self.selected_node()
        targets = [n.pid] if n is not None and n.pid in self.s.leaking else list(self.s.leaking)
        if targets:
            self.s.ack_leak(targets)
            self.flash(f"acked {len(targets)} leak{'s' if len(targets) != 1 else ''} - back if it gets 1.5x worse")
        else:
            self.flash("nothing leaking")

    def selected_pid(self):
        n = self.selected_node()
        if n is None or n.pid is None:
            self.flash("select a process first")
            return None
        return n.pid

    def key_term(self):
        pid = self.selected_pid()
        if pid is not None:
            self.ask_signal(pid, "TERM", signal.SIGTERM)

    def key_signal(self):
        pid = self.selected_pid()
        if pid is not None:
            self.sigmenu = pid

    def key_nicer(self):
        pid = self.selected_pid()
        if pid is not None:
            self.renice(pid, 1)

    def key_greedier(self):
        pid = self.selected_pid()
        if pid is not None:
            self.renice(pid, -1)

    def key_network(self):
        """off -> quiet (packets + stubs) -> full lines -> off"""
        if not self.net_on:
            self.net_on, self.beams_full = True, False
            self.net.sample(self.scope_pids(), time.monotonic())
            msg = "network: quiet (select something to see its routes)"
        elif not self.beams_full:
            self.beams_full = True
            msg = "network: all routes"
        else:
            self.net_on, self.beams_full = False, BEAMS_FULL
            self.hosts = []
            if isinstance(self.sel, tuple) and self.sel[0] == "host":
                self.sel = None
            msg = "network off"
        self.flash(msg + ("" if self.net.has_ss or not self.net_on else " (no ss: no live rates)"))

    def key_trace(self):
        self.net.trace_on = not self.net.trace_on
        if not self.net.tracer:
            self.flash("no tracepath/traceroute installed")
        else:
            self.flash("hop tracing on" if self.net.trace_on else "hop tracing off")

    def key_rdns(self):
        self.net.rdns = not self.net.rdns
        self.flash("hosts: names (reverse dns)" if self.net.rdns else "hosts: raw ips")

    def key_sweep(self):
        self.ask_sweep()

    def key_portscan(self):
        self.ask_portscan()

    def key_rollup(self):
        self.rollup = not self.rollup
        self.flash("Σ subtree totals" if self.rollup else "self only")
        self.resort()

    def key_sort(self):
        self.sort_i = (self.sort_i + 1) % len(SORTS)
        self.flash(f"sorting by {SORTS[self.sort_i]}")
        self.resort()

    def key_order(self):
        self.desc = not self.desc
        self.resort()

    def key_resort(self):
        self.resort()
        self.flash("re-sorted")

    def key_colors(self):
        self.color_mode = "heat" if self.color_mode == "branch" else "branch"
        self.flash(f"color: {self.color_mode}")

    def key_pss(self):
        self.s.use_pss = not self.s.use_pss
        self.s.hist.clear()
        self.s.leaking = {}
        self.s.sample()
        self.last_sample = time.monotonic()
        self.flash("memory: pss (shared pages split fairly)" if self.s.use_pss else "memory: rss")

    def key_names(self):
        """0 (all) -> 1 -> 2 -> ... -> depth-1 -> back to all"""
        nd = self.namedepth + 1
        self.namedepth = 0 if nd >= self.depth else nd
        if not self.namedepth:
            self.flash("names: all levels")
        elif self.namedepth == 1:
            self.flash("names: orbs only")
        else:
            self.flash(f"names: {self.namedepth} levels deep")

    def key_logs(self):
        self.show_logs = not self.show_logs
        self.log_focus = self.log_focus and self.show_logs
        missing = "" if self.logs.has or not self.show_logs else " (no journalctl or readable dmesg)"
        self.flash(("log pane on" if self.show_logs else "log pane off") + missing)

    def key_log_focus(self):
        self.log_focus = not self.log_focus
        if self.log_focus and not self.show_logs:
            self.show_logs = True

    def key_gpu_labels(self):
        self.show_gpu = not self.show_gpu
        missing = "" if self.gpu.has else " (no nvidia gpu found)"
        self.flash(("gpu labels on" if self.show_gpu else "gpu labels off") + missing)

    def key_intel(self):
        on = self.intel.toggle_online()
        state = "online lookups on" if on else "online lookups off"
        self.flash(f"{state} · {self.intel.summary()}")
        self.msg_t = time.monotonic() + 2

    def toggle(self, action):
        """the plain on/off switches (TOGGLES), some of which say so in the status line"""
        attr, said = TOGGLES[action]
        setattr(self, attr, not getattr(self, attr))
        if said:
            self.flash(said[0] if getattr(self, attr) else said[1])


TOGGLES = {
    "cpu_labels": ("show_cpu", None),
    "mem_labels": ("show_mem", None),
    "tracks": ("show_rings", None),
    "info": ("show_info", None),
    "tethers": ("show_tethers", ("tethers on", "tethers off")),
    "stats": ("show_hud", ("system stats on", "system stats off")),
    "help": ("show_help", None),
    "spin": ("spin", None),
    "pause": ("paused", ("paused", "live")),
}
