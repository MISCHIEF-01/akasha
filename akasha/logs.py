"""
the log pane: the kernel's latest messages (your dmesg), and when a process is selected, its own
journal lines plus any kernel lines that name it. read through journalctl, which works for anyone
in wheel / systemd-journal even where dmesg is restricted; falls back to dmesg where that's allowed.
"""

import atexit
import collections
import json
import os
import re
import shutil
import subprocess
import threading
import time

from .config import LOG_HISTORY, LOG_REFRESH, LOGS

MAX_PIDS = 64
NET_UNITS = ("NetworkManager", "systemd-networkd", "iwd", "wpa_supplicant", "dhcpcd", "connman")


def entry(d, source):
    """journalctl -o json line -> (ts seconds, priority, message, pid | None, comm | None, source)"""
    msg = d.get("MESSAGE", "")
    if isinstance(msg, list):
        msg = bytes(msg).decode("utf-8", "replace")
    try:
        ts = int(d.get("__REALTIME_TIMESTAMP", 0)) / 1e6
        prio = int(d.get("PRIORITY", 6))
        pid = int(d["_PID"]) if d.get("_PID") else None
    except ValueError:
        ts, prio, pid = 0.0, 6, None
    return ts, prio, " ".join(str(msg).split()), pid, d.get("_COMM"), source


def names_pid(text, pids):
    """does a kernel line clearly point at one of these pids? (comm[1234], process 1234, pid=1234 -
    never a bare number: small pids would match half the log)"""
    for pid in pids:
        if re.search(rf"\[{pid}\]|\bprocess {pid}\b|\bpid[ =:]{pid}\b", text, re.I):
            return True
    return False


def ifaces():
    """network interfaces worth hearing about (not lo)"""
    try:
        return sorted(n for n in os.listdir("/sys/class/net") if n != "lo")
    except OSError:
        return []


_NM_STATE = re.compile(r"device \((\S+)\): state change: ([\w-]+) -> ([\w-]+)(?: \(reason '([^']*)')?")
_NM_DHCP = re.compile(r"dhcp[46] \((\S+)\):.*new lease.*address=([0-9a-f.:]+)")
_NM_GLOBAL = re.compile(r"NetworkManager state is now (\w+)")
_KEEP = re.compile(
    r"(gained|lost) carrier|dhcpv[46] address|link (up|down)|CTRL-EVENT-(DIS)?CONNECTED|"
    r"connected to|disconnected from|lease of|link is (up|down)|link becomes ready",
    re.I,
)


def net_line(e):
    """a network daemon's log entry -> the short version worth showing, or None for chatter.
    NetworkManager's state machine reads as '<dev> connected / disconnected / failed'"""
    ts, prio, msg, pid, comm, src = e[:6]
    m = _NM_STATE.search(msg)
    if m:
        dev, old, new, why = m.groups()
        if dev == "lo":
            return None
        why = f" ({why})" if why and why not in ("none", "unknown") else ""
        if new == "activated":
            return ts, 5, f"{dev} connected", pid, comm, src
        if new == "failed":
            return ts, 3, f"{dev} connection failed{why}", pid, comm, src
        if new in ("disconnected", "unavailable") and old not in (
            "disconnected",
            "unavailable",
            "unmanaged",
            "prepare",
            "config",
            "need-auth",
        ):
            meant = m.group(4) in ("sleeping", "user-requested", "removed")
            return ts, 5 if meant else 3 if old == "activated" else 4, f"{dev} disconnected{why}", pid, comm, src
        return None
    m = _NM_DHCP.search(msg)
    if m:
        return ts, 6, f"{m.group(1)} got {m.group(2)} by dhcp", pid, comm, src
    m = _NM_GLOBAL.search(msg)
    if m:
        st = m.group(1).lower().replace("_", " ")
        prio = 3 if st == "disconnected" else 4 if st in ("connected site", "connected local") else 5
        return ts, prio, f"network: {st}", pid, comm, src
    if _KEEP.search(msg) and "NetworkManager" not in (comm or ""):
        return (
            ts,
            min(prio, 3 if re.search(r"lost carrier|link (is )?down|DISCONNECTED", msg, re.I) else 6),
            msg,
            pid,
            comm,
            src,
        )
    return None


def net_kernel(e, names):
    """a kernel line about one of these interfaces (link up/down, driver resets); None otherwise"""
    if not names or not re.search(r"\b(" + "|".join(map(re.escape, names)) + r")\b", e[2]):
        return None
    if re.search(r"link is down|lost carrier", e[2], re.I):
        return e[:1] + (min(e[1], 3),) + e[2:6]
    return e[:6]


class LogMon:
    def __init__(self):
        self.kernel = collections.deque(maxlen=400)
        self._lock = threading.Lock()
        self.has = False
        self.source = None
        self.sel_key = None
        self.proc_lines = []
        self._want = None
        self._procs = []
        self._started = False
        self.netsys = collections.deque(maxlen=200)
        self._net_started = False
        self.ifaces = []

    def follow_kernel(self):
        """yield kernel entries forever: a short backlog, then new ones as they arrive"""
        if shutil.which("journalctl"):
            p = subprocess.Popen(
                ["journalctl", "-k", "-f", "-n", "60", "-o", "json", "-q", "--no-pager"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            self._procs.append(p)
            for line in p.stdout:
                try:
                    yield entry(json.loads(line), "kernel")
                except ValueError:
                    continue
        elif shutil.which("dmesg"):
            p = subprocess.Popen(
                ["dmesg", "-w", "-x", "--time-format", "iso"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            self._procs.append(p)
            lv = {"emerg": 0, "alert": 1, "crit": 2, "err": 3, "warn": 4, "notice": 5, "info": 6, "debug": 7}
            for line in p.stdout:
                m = re.match(r"\S+\s*:(\w+)\s*:\s*(\S+)\s+(.*)", line)
                if m:
                    yield time.time(), lv.get(m.group(2), 6), m.group(3).strip(), None, None, "kernel"

    def follow_netsys(self):
        """yield the network daemons' journal entries forever: a backlog, then new ones"""
        if not shutil.which("journalctl"):
            return
        p = subprocess.Popen(
            ["journalctl", "-f", "-b", "-n", "2000", "-o", "json", "-q", "--no-pager"]
            + [f"_SYSTEMD_UNIT={u}.service" for u in NET_UNITS],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self._procs.append(p)
        for line in p.stdout:
            try:
                yield entry(json.loads(line), "net")
            except ValueError:
                continue

    def query_procs(self, pids):
        """this boot's journal lines from any of these pids, newest last"""
        if not shutil.which("journalctl"):
            return []
        try:
            r = subprocess.run(
                ["journalctl", "-b", "-o", "json", "-n", str(LOG_HISTORY), "-q", "--no-pager"]
                + [f"_PID={p}" for p in pids],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        out = []
        for line in r.stdout.splitlines():
            try:
                out.append(entry(json.loads(line), "journal"))
            except ValueError:
                pass
        return out

    def start(self):
        if self._started or not LOGS:
            return
        self._started = True
        self.has = bool(shutil.which("journalctl") or shutil.which("dmesg"))
        atexit.register(self.stop)

        def kernel():
            got = False
            for e in self.follow_kernel():
                got = True
                with self._lock:
                    self.kernel.append(e)
            if not got:
                self.has = False

        def procs():
            last = (None, 0.0)
            while True:
                want = self._want
                if want and (want[0] != last[0] or time.monotonic() - last[1] >= LOG_REFRESH):
                    key, pids = want
                    lines = self.query_procs(pids) if pids else []
                    if self._want and self._want[0] == key:
                        self.proc_lines, self.sel_key = lines, key
                    last = (key, time.monotonic())
                time.sleep(0.1)

        threading.Thread(target=kernel, daemon=True).start()
        threading.Thread(target=procs, daemon=True).start()

    def want_net(self):
        """the network view opened: start following the network daemons too (once)"""
        if self._net_started or not LOGS:
            return
        self._net_started = True
        self.ifaces = ifaces()

        rank = {"disconnected": 0, "connecting": 1, "connected local": 2, "connected site": 3, "connected global": 4}

        def follow():
            leases = set()
            state = None
            for e in self.follow_netsys():
                e = net_line(e)
                if e and e[2].startswith("network: "):
                    st = e[2][9:]
                    down = state in rank and st in rank and rank[st] < rank[state] and state.startswith("connected")
                    if not down:
                        e = e[:1] + (5,) + e[2:]
                    state = st
                if e and "by dhcp" in e[2]:
                    if e[2] in leases:
                        continue
                    leases.add(e[2])
                elif e and not e[2].startswith("network: ") and re.search(r" (dis)?connected\b|failed", e[2]):
                    leases.clear()
                if e:
                    with self._lock:
                        self.netsys.append(e)

        threading.Thread(target=follow, daemon=True).start()

    def net_lines(self):
        """the system's side of the network log: daemons' state changes and kernel interface lines"""
        with self._lock:
            kern, daemons = list(self.kernel), list(self.netsys)
        kern = [k for k in (net_kernel(e, self.ifaces) for e in kern) if k]
        return sorted(kern + daemons, key=lambda e: e[0])

    def stop(self):
        for p in self._procs:
            try:
                p.terminate()
            except OSError:
                pass

    def watch(self, key, pids):
        """the pane is about these pids now (key=None: back to the kernel tail)"""
        self._want = (key, list(pids)[:MAX_PIDS]) if key is not None else None

    def lines(self, key, pids, n):
        """what the pane shows: (header, [entries]) - the kernel tail, or one process's story"""
        with self._lock:
            kernel = list(self.kernel)
        if key is None:
            return None, kernel[-n:]
        mine = self.proc_lines if self.sel_key == key else []
        kern = [e for e in kernel if names_pid(e[2], pids)]
        return key, sorted(mine + kern, key=lambda e: e[0])[-n:]
