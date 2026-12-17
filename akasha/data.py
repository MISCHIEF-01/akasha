"""process + system sampling straight from /proc"""

import collections
import os
import pwd
import re
import socket
import struct
import time

from .config import (
    HIST_LEN,
    INTERVAL,
    LEAK_COOLDOWN,
    LEAK_ESCALATE,
    LEAK_LOUD,
    LEAK_MIN_FRAC,
    LEAK_MIN_MB,
    LEAK_MONO,
    LEAK_PLATEAU,
    LEAK_WINDOW,
)

CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


class Proc:
    __slots__ = (
        "pid",
        "ppid",
        "name",
        "state",
        "ticks",
        "rss",
        "threads",
        "cpu",
        "mem",
        "tcpu",
        "trss",
        "tmem",
        "ndesc",
        "pss",
        "nice",
        "gpu",
        "vram",
        "tgpu",
        "tvram",
    )


class Sampler:
    """Snapshots /proc. CPU% is a delta between two samples, like top does."""

    def __init__(self):
        self.gpu = None
        self.procs = {}
        self.children = {}
        self._prev = {}
        self._prev_t = None
        self.memtotal = self._memtotal()
        self._detail_cache = {}
        self.use_pss = False
        self.hist = {}
        self.dstreak = {}
        self.leaking = {}
        self.leak_meta = {}
        self.last_now = 0.0
        self.leak_below = set()
        self.leak_window = LEAK_WINDOW
        self.interval = INTERVAL
        self.sample_id = 0
        self._listen = (None, {})
        self.events = collections.deque(maxlen=64)
        self.died = []
        self.born = []
        self.sys = {}
        self.sys_hist = collections.deque(maxlen=HIST_LEN)
        self._sysprev = None

    @staticmethod
    def _memtotal():
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) * 1024
        except OSError:
            pass
        return 1

    def sample(self):
        now = time.monotonic()
        dt = (now - self._prev_t) if self._prev_t else None
        procs, ticks_now = {}, {}
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                with open(f"/proc/{d}/stat", "rb") as f:
                    raw = f.read().decode("utf-8", "replace")
            except OSError:
                continue
            l, r = raw.find("("), raw.rfind(")")
            if l < 0 or r < 0:
                continue
            fld = raw[r + 2 :].split()
            try:
                p = Proc()
                p.pid = int(d)
                p.name = raw[l + 1 : r]
                p.state = fld[0]
                p.ppid = int(fld[1])
                p.ticks = int(fld[11]) + int(fld[12])
                p.threads = int(fld[17])
                p.nice = int(fld[16])
                p.rss = int(fld[21]) * PAGE
            except (IndexError, ValueError):
                continue
            p.pss = False
            if self.use_pss and p.rss:
                try:
                    with open(f"/proc/{d}/smaps_rollup") as f:
                        for line in f:
                            if line.startswith("Pss:"):
                                p.rss = int(line.split()[1]) * 1024
                                p.pss = True
                                break
                except OSError:
                    pass
            prev = self._prev.get(p.pid)
            if dt and prev is not None:
                p.cpu = max(0.0, (p.ticks - prev) / CLK_TCK / dt * 100)
            else:
                p.cpu = 0.0
            p.mem = p.rss / self.memtotal * 100
            p.gpu, p.vram = self.gpu.procs.get(p.pid, (0.0, 0)) if self.gpu is not None else (0.0, 0)
            procs[p.pid] = p
            ticks_now[p.pid] = p.ticks
        children = {}
        for p in procs.values():
            if p.ppid != p.pid:
                children.setdefault(p.ppid, []).append(p.pid)
        roots = [p for p in procs.values() if p.ppid not in procs]
        order, seen, stack = [], set(), [p.pid for p in roots]
        while stack:
            pid = stack.pop()
            if pid in seen:
                continue
            seen.add(pid)
            order.append(pid)
            stack.extend(children.get(pid, ()))
        for p in procs.values():
            p.tcpu, p.trss, p.ndesc = p.cpu, p.rss, 0
            p.tgpu, p.tvram = p.gpu, p.vram
        for pid in reversed(order):
            p = procs[pid]
            for k in children.get(pid, ()):
                c = procs.get(k)
                if c is not None:
                    p.tcpu += c.tcpu
                    p.trss += c.trss
                    p.tgpu += c.tgpu
                    p.tvram += c.tvram
                    p.ndesc += 1 + c.ndesc
        for p in procs.values():
            p.tmem = p.trss / self.memtotal * 100
        old = self.procs
        if old:
            born = [procs[k] for k in procs.keys() - old.keys()]
            dead = [old[k] for k in old.keys() - procs.keys()]

            def lineage(p, tree):
                seen, q = set(), p.ppid
                while q in tree and q not in seen:
                    seen.add(q)
                    q = tree[q].ppid
                return frozenset(seen)

            for p in sorted(born, key=lambda p: p.pid):
                self.events.append((now, "+", p.pid, p.name, lineage(p, procs)))
            for p in sorted(dead, key=lambda p: p.pid):
                self.events.append((now, "-", p.pid, p.name, lineage(p, old)))
            self.died = [(p.pid, p.name) for p in dead]
            self.born = [p.pid for p in born]
        self.procs, self.children = procs, children
        self._prev, self._prev_t = ticks_now, now
        self._detail_cache.clear()
        self.sample_id += 1
        self._track(now)
        self._system(now)

    _DISK = re.compile(r"^(sd[a-z]+|hd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")

    def _system(self, now):
        """whole-machine stats: cpu per core, load, memory, net + disk throughput, task states"""
        raw = {"t": now, "cpu": [], "net": (0, 0), "disk": (0, 0)}
        try:
            with open("/proc/stat") as f:
                for line in f:
                    if line.startswith("cpu"):
                        v = [int(x) for x in line.split()[1:]]
                        idle = v[3] + (v[4] if len(v) > 4 else 0)
                        raw["cpu"].append((sum(v[:8]), idle, v[4] if len(v) > 4 else 0))
        except OSError:
            pass
        raw["ifaces"] = {}
        try:
            rx = tx = 0
            with open("/proc/net/dev") as f:
                for line in list(f)[2:]:
                    name, data = line.split(":", 1)
                    name = name.strip()
                    if name == "lo":
                        continue
                    d = data.split()
                    rx += int(d[0])
                    tx += int(d[8])
                    raw["ifaces"][name] = (int(d[0]), int(d[8]))
            raw["net"] = (rx, tx)
        except (OSError, ValueError, IndexError):
            pass
        gw = None
        try:
            with open("/proc/net/route") as f:
                next(f)
                for line in f:
                    fl = line.split()
                    if fl[1] == "00000000" and int(fl[3], 16) & 2:
                        gw = (socket.inet_ntoa(struct.pack("<I", int(fl[2], 16))), fl[0])
                        break
        except (OSError, StopIteration, ValueError, IndexError):
            pass
        try:
            rd = wr = 0
            with open("/proc/diskstats") as f:
                for line in f:
                    d = line.split()
                    if len(d) > 9 and self._DISK.match(d[2]):
                        rd += int(d[5]) * 512
                        wr += int(d[9]) * 512
            raw["disk"] = (rd, wr)
        except (OSError, ValueError):
            pass
        mi = {}
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    mi[k] = int(v.split()[0]) * 1024
        except (OSError, ValueError):
            pass
        try:
            with open("/proc/loadavg") as f:
                la = f.read().split()
            load = tuple(float(x) for x in la[:3])
        except (OSError, ValueError):
            load = (0.0, 0.0, 0.0)
        try:
            with open("/proc/uptime") as f:
                uptime = float(f.read().split()[0])
        except (OSError, ValueError):
            uptime = 0.0

        prev, out = self._sysprev, {}
        if prev and prev["cpu"] and len(prev["cpu"]) == len(raw["cpu"]):
            pct = []
            for (tot, idle, iow), (ptot, pidle, piow) in zip(raw["cpu"], prev["cpu"]):
                dt_ = max(1, tot - ptot)
                pct.append((100.0 * (1 - (idle - pidle) / dt_), 100.0 * (iow - piow) / dt_))
            out["cpu"], out["iowait"] = pct[0]
            out["cores"] = [c for c, _ in pct[1:]]
            el = max(1e-6, now - prev["t"])
            out["net"] = tuple(max(0, (a - b) / el) for a, b in zip(raw["net"], prev["net"]))
            out["disk"] = tuple(max(0, (a - b) / el) for a, b in zip(raw["disk"], prev["disk"]))
            out["ifaces"] = {
                k: tuple(max(0, (a - b) / el) for a, b in zip(v, prev["ifaces"].get(k, v)))
                for k, v in raw["ifaces"].items()
            }
        else:
            out.update(
                cpu=0.0,
                iowait=0.0,
                cores=[0.0] * max(0, len(raw["cpu"]) - 1),
                net=(0, 0),
                disk=(0, 0),
                ifaces={k: (0, 0) for k in raw["ifaces"]},
            )
        out["gw"] = gw
        self._sysprev = raw
        total, avail = mi.get("MemTotal", 0), mi.get("MemAvailable", 0)
        out.update(
            load=load,
            uptime=uptime,
            mem_total=total,
            mem_used=max(0, total - avail),
            mem_avail=avail,
            cache=mi.get("Cached", 0) + mi.get("Buffers", 0),
            swap_total=mi.get("SwapTotal", 0),
            swap_used=max(0, mi.get("SwapTotal", 0) - mi.get("SwapFree", 0)),
        )
        states = collections.Counter(p.state for p in self.procs.values())
        out["states"] = states
        out["threads"] = sum(p.threads for p in self.procs.values())
        self.sys = out
        self.sys_hist.append((out["cpu"], out["mem_used"]))

    def _track(self, now):
        """history for sparklines, D-state streaks, leak radar"""
        P = self.procs
        keep = max(HIST_LEN, int(self.leak_window / max(0.5, self.interval)) + 4)
        for pid in [k for k in self.hist if k not in P]:
            del self.hist[pid]
        for pid in [k for k in self.dstreak if k not in P]:
            del self.dstreak[pid]
        leaking = {}
        for pid, p in P.items():
            h = self.hist.get(pid)
            if h is None:
                h = self.hist[pid] = collections.deque(maxlen=keep)
            h.append((now, p.cpu, p.rss, p.tcpu, p.trss))
            self.dstreak[pid] = self.dstreak.get(pid, 0) + 1 if p.state == "D" else 0
            pts = [x for x in h if x[0] >= now - self.leak_window]
            if len(pts) < 8 or pts[-1][0] - pts[0][0] < self.leak_window * 0.6:
                continue
            first, last = pts[0][2], pts[-1][2]
            grew = last - first
            ups = sum(1 for a, b in zip(pts, pts[1:]) if b[2] >= a[2])
            steady = ups / (len(pts) - 1) >= LEAK_MONO
            big = grew >= LEAK_MIN_MB * (1 << 20) and grew >= LEAK_MIN_FRAC * max(first, 1)
            still = pid in self.leaking and grew >= LEAK_PLATEAU * LEAK_MIN_MB * (1 << 20)
            if (big and steady) or still:
                leaking[pid] = (grew, pts[-1][0] - pts[0][0])
        meta = {}
        for pid in leaking:
            rss = P[pid].rss
            m = self.leak_meta.get(pid) or {"base": rss, "loud_until": now + LEAK_LOUD}
            worse = rss >= m["base"] * LEAK_ESCALATE and rss - m["base"] >= LEAK_MIN_MB * (1 << 20)
            if now >= m["loud_until"] + LEAK_COOLDOWN and worse:
                m["base"], m["loud_until"] = rss, now + LEAK_LOUD
            m["loud"] = now < m["loud_until"]
            meta[pid] = m
        self.leak_meta = meta
        self.last_now = now
        self.leaking = leaking
        below = set()
        for pid in leaking:
            q = P[pid].ppid
            while q in P and q not in below:
                below.add(q)
                q = P[q].ppid
        self.leak_below = below

    def ack_leak(self, pids):
        """silence the banner now; it comes back only if the process keeps growing"""
        for pid in pids:
            m = self.leak_meta.get(pid)
            if m and pid in self.procs:
                m["base"], m["loud_until"], m["loud"] = self.procs[pid].rss, self.last_now, False

    def loud(self, pid):
        m = self.leak_meta.get(pid)
        return bool(m and m.get("loud"))

    def listen_map(self):
        """socket inode -> 'tcp/8080' for listening sockets, cached per sample"""
        if self._listen[0] == self.sample_id:
            return self._listen[1]
        m = {}
        for fname, proto in (("tcp", "tcp"), ("tcp6", "tcp"), ("udp", "udp"), ("udp6", "udp")):
            try:
                with open(f"/proc/net/{fname}") as f:
                    next(f)
                    for line in f:
                        fl = line.split()
                        st, ino = fl[3], fl[9]
                        port = int(fl[1].rsplit(":", 1)[1], 16)
                        rport = int(fl[2].rsplit(":", 1)[1], 16)
                        if (proto == "tcp" and st == "0A") or (proto == "udp" and st == "07" and rport == 0):
                            m[ino] = f"{proto}/{port}"
            except (OSError, StopIteration, IndexError, ValueError):
                pass
        self._listen = (self.sample_id, m)
        return m

    def details(self, pid):
        """user, cmdline, open fd count, listening ports - only fetched for what's selected"""
        if pid in self._detail_cache:
            return self._detail_cache[pid]
        user, cmd, nfd, ports = "?", "", None, None
        try:
            uid = os.stat(f"/proc/{pid}").st_uid
            try:
                user = pwd.getpwuid(uid).pw_name
            except KeyError:
                user = str(uid)
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
        except OSError:
            pass
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
            nfd = len(fds)
            lm = self.listen_map()
            found = set()
            for fd in fds:
                try:
                    tgt = os.readlink(f"/proc/{pid}/fd/{fd}")
                except OSError:
                    continue
                if tgt.startswith("socket:["):
                    ino = tgt[8:-1]
                    if ino in lm:
                        found.add(lm[ino])
            ports = sorted(found, key=lambda x: (x[:3], int(x[4:])))
        except OSError:
            pass
        d = {"user": user, "cmd": cmd, "nfd": nfd, "ports": ports}
        self._detail_cache[pid] = d
        return d


def human(n):
    for unit in "BKMGT":
        if n < 1024:
            return f"{n:.0f}{unit}" if unit == "B" or n >= 10 else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.0f}P"
