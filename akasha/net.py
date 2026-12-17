"""network: sockets from /proc/net, ss byte counters + rtt, reverse dns, traceroute"""

import os
import queue
import re
import shutil
import socket
import struct
import subprocess
import threading
import time

from .config import RDNS, RDNS_THREADS, TRACE, TRACE_MAX_HOPS, TRACE_QUIET_STOP, TRACE_THREADS, TRACE_TIMEOUT, TRACE_TTL

TCP_STATES = {
    "01": "ESTAB",
    "02": "SYN-SENT",
    "03": "SYN-RECV",
    "04": "FIN-WAIT1",
    "05": "FIN-WAIT2",
    "06": "TIME-WAIT",
    "07": "CLOSE",
    "08": "CLOSE-WAIT",
    "09": "LAST-ACK",
    "0A": "LISTEN",
    "0B": "CLOSING",
}


def _hex_ip(h):
    """/proc/net/tcp address -> printable ip. v4 is one little-endian u32, v6 is four of them"""
    if len(h) == 8:
        return socket.inet_ntoa(struct.pack("<I", int(h, 16)))
    raw = b"".join(struct.pack("<I", int(h[i : i + 8], 16)) for i in range(0, 32, 8))
    ip = socket.inet_ntop(socket.AF_INET6, raw)
    return ip[7:] if ip.startswith("::ffff:") and "." in ip else ip


def _ss_addr(a):
    """'[::ffff:1.2.3.4]:443' / '1.2.3.4:443' / '[::1]:631' / '*:22' -> (ip, port)"""
    ip, _, port = a.rpartition(":")
    ip = ip.strip("[]")
    if "%" in ip:
        ip = ip.split("%", 1)[0]
    if ip.startswith("::ffff:") and "." in ip:
        ip = ip[7:]
    try:
        return ip, int(port)
    except ValueError:
        return ip, 0


_TP = re.compile(r"^\s*(\d+)\??:\s+(.*)$")
_TR = re.compile(r"^\s*(\d+)\s+(.*)$")


def parse_tracepath(out):
    """tracepath -n output -> [(ip | None, rtt_ms | None)] by hop"""
    hops = {}
    for line in out.splitlines():
        m = _TP.match(line)
        if not m:
            continue
        ttl, rest = int(m.group(1)), m.group(2).split()
        if not rest or rest[0] == "[LOCALHOST]":
            continue
        if ttl in hops and hops[ttl][0]:
            continue
        if rest[0] == "no":
            hops.setdefault(ttl, (None, None))
            continue
        rtt = None
        for tok in rest[1:]:
            if tok.endswith("ms"):
                try:
                    rtt = float(tok[:-2])
                    break
                except ValueError:
                    pass
        hops[ttl] = (rest[0], rtt)
    return [hops[k] for k in sorted(hops)]


def parse_traceroute(out):
    """traceroute -n -q1 output -> [(ip | None, rtt_ms | None)] by hop"""
    hops = []
    for line in out.splitlines():
        m = _TR.match(line)
        if not m:
            continue
        rest = m.group(2).split()
        if not rest or rest[0] == "*":
            hops.append((None, None))
            continue
        rtt = None
        if len(rest) >= 3 and rest[2] == "ms":
            try:
                rtt = float(rest[1])
            except ValueError:
                pass
        hops.append((rest[0], rtt))
    return hops


def is_loopback(ip):
    return ip.startswith("127.") or ip == "::1"


def short_domain(host):
    """group hosts into 'organizations': lb-140-82.iad.github.com -> github.com, x.bbc.co.uk -> bbc.co.uk"""
    parts = host.rstrip(".").split(".")
    if len(parts) <= 2:
        return host.rstrip(".")
    if len(parts[-1]) == 2 and len(parts[-2]) <= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


class NetMon:
    """
    Sockets for a set of pids, classified into listening / local bridge / remote, plus per-connection
    byte rates from `ss -tinHO` (tcp only) and a background reverse-DNS cache.
    Only sampled while the network overlay is on.
    """

    def __init__(self):
        self.rdns = RDNS
        self.names = {}
        self._pending = set()
        self._q = queue.Queue()
        self._threads = []
        self.has_ss = shutil.which("ss") is not None
        self._ss_prev = {}
        self.rates = {}
        self.rtts = {}
        self.stats = {}
        self.trace_on = TRACE
        self.tracer = "traceroute" if shutil.which("traceroute") else "tracepath" if shutil.which("tracepath") else None
        self.traces = {}
        self._tpending = set()
        self._tq = queue.Queue()
        self._tthreads = []
        self.lan = None
        self.conns = []
        self.local_ips = set()
        self.denied = 0

    def _worker(self):
        while True:
            ip = self._q.get()
            try:
                name = socket.gethostbyaddr(ip)[0]
            except (OSError, UnicodeError):
                name = None
            self.names[ip] = name
            self._pending.discard(ip)

    def name_of(self, ip):
        """hostname if we have one; otherwise queue a background lookup and return None"""
        if not self.rdns:
            return None
        if ip in self.names:
            return self.names[ip]
        if ip not in self._pending:
            if not self._threads:
                for _ in range(RDNS_THREADS):
                    t = threading.Thread(target=self._worker, daemon=True)
                    t.start()
                    self._threads.append(t)
            self._pending.add(ip)
            self._q.put(ip)
        return None

    def _local_ips(self):
        ips = {"127.0.0.1", "::1"}
        try:
            with open("/proc/net/fib_trie") as f:
                last = None
                for line in f:
                    s = line.strip()
                    if s.startswith("|--"):
                        last = s[3:].strip()
                    elif "/32 host LOCAL" in s and last:
                        ips.add(last)
        except OSError:
            pass
        try:
            with open("/proc/net/if_inet6") as f:
                for line in f:
                    h = line.split()[0]
                    ips.add(socket.inet_ntop(socket.AF_INET6, bytes.fromhex(h)))
        except (OSError, ValueError, IndexError):
            pass
        return ips

    def _sockets(self):
        """inode -> socket dict, from /proc/net/{tcp,tcp6,udp,udp6}"""
        out = {}
        for fname, proto in (("tcp", "tcp"), ("tcp6", "tcp"), ("udp", "udp"), ("udp6", "udp")):
            try:
                with open(f"/proc/net/{fname}") as f:
                    next(f)
                    for line in f:
                        fl = line.split()
                        if len(fl) < 10 or fl[9] == "0":
                            continue
                        lh, lp = fl[1].split(":")
                        rh, rp = fl[2].split(":")
                        st = fl[3]
                        rport = int(rp, 16)
                        if proto == "tcp":
                            state = TCP_STATES.get(st, st)
                        else:
                            state = "LISTEN" if (st == "07" and rport == 0) else "ESTAB"
                        out[fl[9]] = {
                            "proto": proto,
                            "lip": _hex_ip(lh),
                            "lport": int(lp, 16),
                            "rip": _hex_ip(rh),
                            "rport": rport,
                            "state": state,
                        }
            except (OSError, StopIteration, ValueError):
                pass
        return out

    def _ss_rates(self, now):
        if not self.has_ss:
            return
        try:
            out = subprocess.run(["ss", "-tinHO"], capture_output=True, text=True, timeout=1.0).stdout
        except (OSError, subprocess.SubprocessError):
            self.has_ss = False
            return
        cur, rates, rtts, stats = {}, {}, {}, {}
        for line in out.splitlines():
            fl = line.split()
            if len(fl) < 5 or fl[0] != "ESTAB":
                continue
            lip, lport = _ss_addr(fl[3])
            rip, rport = _ss_addr(fl[4])
            acked = recv = 0
            rtt = None
            sent = retrans = 0
            for tok in fl[5:]:
                if tok.startswith("bytes_acked:"):
                    acked = int(tok[12:])
                elif tok.startswith("bytes_received:"):
                    recv = int(tok[15:])
                elif tok.startswith("bytes_sent:"):
                    sent = int(tok[11:])
                elif tok.startswith("retrans:"):
                    try:
                        retrans = int(tok[8:].split("/", 1)[1])
                    except (ValueError, IndexError):
                        pass
                elif tok.startswith("rtt:"):
                    try:
                        rtt = float(tok[4:].split("/", 1)[0])
                    except ValueError:
                        pass
            key = (lip, lport, rip, rport)
            stats[key] = (sent or acked, recv, retrans)
            if rtt is not None:
                rtts[key] = rtt
            cur[key] = (now, acked, recv)
            prev = self._ss_prev.get(key)
            if prev and now > prev[0]:
                dt = now - prev[0]
                rates[key] = (max(0, acked - prev[1]) / dt, max(0, recv - prev[2]) / dt)
        self._ss_prev, self.rates, self.rtts, self.stats = cur, rates, rtts, stats

    def sample(self, pids, now):
        """refresh sockets for these pids (only reads fds of in-scope processes)"""
        self.local_ips = self._local_ips()
        socks = self._sockets()
        owner, denied = {}, 0
        for pid in pids:
            try:
                fds = os.listdir(f"/proc/{pid}/fd")
            except OSError:
                denied += 1
                continue
            for fd in fds:
                try:
                    tgt = os.readlink(f"/proc/{pid}/fd/{fd}")
                except OSError:
                    continue
                if tgt.startswith("socket:["):
                    ino = tgt[8:-1]
                    if ino in socks:
                        owner.setdefault(ino, pid)
        self.denied = denied
        self._ss_rates(now)
        conns = []
        by_addr = {}
        for ino, pid in owner.items():
            c = dict(socks[ino], pid=pid)
            if c["state"] == "LISTEN":
                c["kind"] = "listen"
            elif c["rip"] in self.local_ips or is_loopback(c["rip"]):
                c["kind"] = "local"
            else:
                c["kind"] = "remote"
            k4 = (c["lip"], c["lport"], c["rip"], c["rport"])
            tx, rx = self.rates.get(k4, (0.0, 0.0))
            c["tx"], c["rx"] = tx, rx
            c["rtt"] = self.rtts.get(k4)
            c["sent"], c["recvd"], c["retrans"] = self.stats.get(k4, (0, 0, 0))
            conns.append(c)
            by_addr[(c["lip"], c["lport"])] = c
        for c in conns:
            if c["kind"] == "local":
                peer = by_addr.get((c["rip"], c["rport"]))
                c["peer"] = peer["pid"] if peer and peer["pid"] != c["pid"] else None
        self.conns = conns

    def _trace_worker(self):
        while True:
            ip = self._tq.get()
            hops = []
            parse = parse_tracepath if self.tracer == "tracepath" else parse_traceroute
            cmd = (
                ["tracepath", "-n", "-m", str(TRACE_MAX_HOPS), ip]
                if self.tracer == "tracepath"
                else ["traceroute", "-n", "-q", "1", "-w", "1", "-m", str(TRACE_MAX_HOPS), ip]
            )
            buf, deadline = [], time.monotonic() + TRACE_TIMEOUT
            if shutil.which("stdbuf"):
                cmd = ["stdbuf", "-oL"] + cmd
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                killer = threading.Timer(TRACE_TIMEOUT, proc.kill)
                killer.daemon = True
                killer.start()
                for line in proc.stdout:
                    buf.append(line)
                    got = parse("".join(buf))
                    silent = 0
                    for ip_, _ in reversed(got):
                        if ip_ is not None:
                            break
                        silent += 1
                    if silent >= TRACE_QUIET_STOP or time.monotonic() > deadline:
                        break
                proc.kill()
                proc.wait()
                killer.cancel()
            except OSError:
                pass
            hops = parse("".join(buf))
            while hops and hops[-1][0] is None:
                hops.pop()
            self.traces[ip] = (time.monotonic(), hops)
            self._tpending.discard(ip)

    def trace_of(self, ip):
        """hops to ip if traced (possibly stale); queues a (re)trace in the background when due"""
        if not self.trace_on or not self.tracer:
            return None
        got = self.traces.get(ip)
        due = got is None or time.monotonic() - got[0] > TRACE_TTL
        if due and ip not in self._tpending:
            if not self._tthreads:
                for _ in range(TRACE_THREADS):
                    t = threading.Thread(target=self._trace_worker, daemon=True)
                    t.start()
                    self._tthreads.append(t)
            self._tpending.add(ip)
            self._tq.put(ip)
        return got[1] if got else None

    def host_key(self, ip):
        """what a remote ip gets grouped under: its org domain (rdns on + resolved) or the ip"""
        if is_loopback(ip) or ip in self.local_ips:
            return "localhost"
        name = self.name_of(ip)
        if self.lan is not None and self.lan.in_lan(ip):
            return ip
        return short_domain(name) if name else ip
