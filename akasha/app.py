"""App: state, the tick loop, and the mixins that do the work"""

import curses
import math
import os
import pwd
import random
import socket
import sys
import time

from .config import (
    BEAMS_FULL,
    BIRTH_SECS,
    CHILDMAX,
    COLOR_MODE,
    CONFIG_WARNINGS,
    DEATH_SECS,
    DISC_MIN,
    EASE_TAU,
    FRAME_MS,
    IDLE_FRAME_MS,
    LAN,
    LAYERMAX,
    LOGS,
    MOTE_SPEED,
    NAME_DEPTH,
    NCPU,
    NET_ENTER_ZOOM,
    NET_ON,
    NETVIEW_AT,
    PSS,
    RDNS,
    RING_LOAD_GAIN,
    RING_SPIN,
    ROLLUP,
    SHOW_CPU,
    SHOW_GPU,
    SHOW_HUD,
    SHOW_INFO,
    SHOW_MEM,
    SHOW_RINGS,
    SHOW_TETHERS,
    SORT,
    SORT_DESC,
    SORTS,
    SPEED,
    SPIN,
    SPIN_MAX,
    SPIN_REF,
    TRACE,
)
from .data import Sampler
from .draw import C, init_colors
from .gpu import GpuMon
from .input import InputMixin
from .intel import IntelMon
from .lan import LanMon
from .layout import LayoutMixin
from .logs import LogMon
from .net import NetMon
from .netlog import NetLog
from .render import RenderMixin
from .splash import splash


class App(LayoutMixin, RenderMixin, InputMixin):
    def __init__(self, scr, args):
        self.scr = scr
        self.s = Sampler()
        self.gpu = self.s.gpu = GpuMon()
        self.gpu.start()
        self.logs = LogMon()
        self.logs.start()
        self.intel = IntelMon()
        self.intel.start()
        self._intel_sel = (None, 0.0)
        self.home_cc = None
        self.home_geo = None
        self.s.leak_window = args.leak_window
        self.s.interval = args.interval
        self.s.use_pss = PSS or args.pss
        self.s.sample()
        self.root = args.root if args.root in self.s.procs else (1 if 1 in self.s.procs else min(self.s.procs))
        self.focus = self.root
        self.sel = None
        self.radius = args.radius
        self._netview = self.radius <= NETVIEW_AT
        if self._netview:
            self.radius = NETVIEW_AT + 1
        self.net_zoom = NET_ENTER_ZOOM
        self.depth = args.depth
        self.layermax = LAYERMAX
        self.childmax = CHILDMAX
        self.interval = args.interval
        self.sort_i = SORTS.index(SORT)
        self.desc = SORT_DESC
        self.show_cpu = SHOW_CPU
        self.show_mem = SHOW_MEM
        self.show_gpu = SHOW_GPU
        self.show_rings = SHOW_RINGS
        self.show_tethers = SHOW_TETHERS and not getattr(args, "no_tethers", False)
        self.show_info = SHOW_INFO
        self.show_hud = SHOW_HUD
        self.show_logs = LOGS
        self.netlog = NetLog()
        self.mouse = None
        self.pane_rect = None
        self.pane_w = None
        self.box_bottom = 0
        self.net_side = {}
        self.hud_box_w = {}
        self.log_focus = False
        self.log_back = 0
        self.log_anchor = None
        self.log_subject = None
        self.log_max = 0
        self.route_cells = {}
        self.route_cells_w = {}
        self._tree_key = None
        self.motion_only = False
        self.namedepth = getattr(args, "namedepth", NAME_DEPTH)
        self.show_help = False
        self.spin = SPIN
        self.paused = False
        self.speed = SPEED
        self.rollup = ROLLUP
        self.pan_x = self.pan_y = 0.0
        self.pan_tx = self.pan_ty = 0.0
        self.drag = None
        self.rpress = False
        self._mlog = open("/tmp/akasha-mouse.log", "a") if os.environ.get("AKASHA_DEBUG_MOUSE") else None
        self.follow = False
        self.locked = False
        self.acquire_t = 0.0
        self._last_sel = None
        self.rot = 0.0
        self.ring_speed = 1.0
        self.mphase = {}
        self.mspeed = {}
        self.mote_parents = set()
        self.frozen = {}
        self.ghosts = []
        self.births = {}
        self.prompt = None
        self.net = NetMon()
        self.lan = self.net.lan = LanMon()
        self.net.rdns = RDNS and not getattr(args, "no_rdns", False)
        self.net_on = NET_ON or getattr(args, "net", False)
        self.beams_full = BEAMS_FULL
        self.hosts = []
        self.host_anim = {}
        self._net_stale = False
        self.hopnodes = {}
        self.routes = {}
        self.hop_anim = {}
        self.net_seq = {}
        self.net_trunk = []
        self.label_push = {}
        self._push_sig = None
        self.hop_parent = {}
        self._layout_dump = os.environ.get("AKASHA_DEBUG_LAYOUT")
        self.net.trace_on = TRACE and not getattr(args, "no_trace", False)
        self.sigmenu = None
        self.color_mode = COLOR_MODE
        self.query = ""
        self.typing = False
        self.matches = []
        self.match_i = 0
        self.pin = None
        self.now = time.monotonic()
        self.dt = 0.0
        self.alpha = 1.0
        self.last_sample = self.now
        self.msg, self.msg_t = "", 0
        self.nodes = []
        self.hits = []
        self.cy = self.cx = 0
        self.map_left = None
        self.map_w = 80
        self._shade_key = None
        self.shade = []
        self.bg = None
        self._bg_key = None
        self._circ = {}
        self.vis = {}
        self.anim = {}
        self.side = {}
        self.lanes = 1
        self.ring_r = float(self.radius)
        self.lane_radii = [float(self.radius)]
        self.disc_target = self.disc_r = max(DISC_MIN, self.radius - 2.0)
        self.who = f"{os.environ.get('USER') or pwd.getpwuid(os.getuid()).pw_name}@{socket.gethostname()}"

    def flash(self, m):
        self.msg, self.msg_t = m, time.monotonic()

    def tick(self):
        now = time.monotonic()
        self.dt = min(0.25, now - self.now)
        self.now = now
        self.alpha = 1 - math.exp(-self.dt / EASE_TAU)
        if not self.paused and now - self.last_sample >= self.interval:
            self.s.sample()
            self.last_sample = now
            onscreen = {n.pid: n for n in self.nodes if n.pid is not None}
            for pid, name in self.s.died:
                n = onscreen.get(pid)
                if n is not None:
                    self.ghosts.append(
                        {
                            "dx": n.fx - self.cx,
                            "dy": n.fy - self.cy,
                            "t0": now,
                            "name": name,
                            "attr": C["branch"][n.color],
                            "level": n.level,
                            "seed": random.random() * 360,
                        }
                    )
                if self.sel == pid:
                    self.sel = None
            self.s.died = []
            for pid in self.s.born:
                self.births[pid] = now
            self.s.born = []
            if self.net_active():
                self.net.sample(self.scope_pids(), now)
                self._net_stale = False
                self.netlog.observe(self)
        if self.netview and LAN:
            self.lan.self_ips = self.net.local_ips
            self.lan.sample(now)
        if self.netview and self.show_logs:
            self.logs.want_net()
        while not self.lan.notes.empty():
            self.flash(self.lan.notes.get())
        if self._net_stale and self.net_active():
            self.net.sample(self.scope_pids(), now)
            self._net_stale = False
            if self.focus not in self.s.procs:
                self.focus = self.root
                self.flash("focus died, back to root")
        self.ghosts = [g for g in self.ghosts if now - g["t0"] < DEATH_SECS]
        if self.births:
            self.births = {k: t for k, t in self.births.items() if now - t < BIRTH_SECS}
        if self.spin:
            P = self.s.procs
            k = 1 - math.exp(-self.dt / 1.5)
            fp = P.get(self.focus)
            load = min(1.0, fp.tcpu / (100.0 * NCPU)) if fp else 0.0
            self.ring_speed += (1 + RING_LOAD_GAIN * load - self.ring_speed) * k
            self.rot = (self.rot + RING_SPIN * self.ring_speed * self.speed * self.dt) % 360
            for pid in self.mote_parents:
                p = P.get(pid)
                if p is None or p.state in "TtZ":
                    continue
                want = 1 + min(SPIN_MAX, self.cpu_of(p) / SPIN_REF)
                sp = self.mspeed.get(pid, want)
                sp += (want - sp) * k
                self.mspeed[pid] = sp
                self.mphase[pid] = (self.mphase.get(pid, 0.0) + MOTE_SPEED * sp * self.speed * self.dt) % 360
            for pid in [q for q in self.mphase if q not in P]:
                self.mphase.pop(pid, None)
                self.mspeed.pop(pid, None)


def run(scr, args):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    scr.keypad(True)
    curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
    curses.mouseinterval(0)
    sys.stdout.write("\033[?1003h")
    sys.stdout.flush()
    init_colors()

    app = App(scr, args)
    if not args.no_splash:
        splash(scr, app)
    if CONFIG_WARNINGS:
        n = len(CONFIG_WARNINGS)
        app.flash(f"config: {n} problem{'s' if n != 1 else ''} - run akasha --check-config")
        app.msg_t = time.monotonic() + 6
    frame_ms = max(10, int(1000 / args.fps)) if args.fps else FRAME_MS
    due = 0.0
    while True:
        now = time.monotonic()
        if now >= due:
            app.tick()
            app.draw()
            idle = not app.spin or app.paused
            due = now + (max(frame_ms, IDLE_FRAME_MS) if idle else frame_ms) / 1000
        scr.timeout(max(1, int((due - time.monotonic()) * 1000)))
        ch = scr.getch()
        if ch == -1:
            continue
        app.motion_only = False
        if app.handle(ch) is False:
            break
        if not app.motion_only:
            due = 0.0
