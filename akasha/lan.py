"""
the local network: devices from the kernel's neighbour (arp) table, pinged in the background for a
latency, plus two opt-in nmap jobs that only ever run after a confirm: a sweep of your own subnet,
and a polite top-ports scan of one device on it. ping and nmap are optional, like ss and traceroute.
"""

import collections
import concurrent.futures
import ipaddress
import queue
import re
import shutil
import socket
import struct
import subprocess
import threading
import time

from .config import LAN_KEEP, LAN_NAME_EVERY, LAN_NAMES, LAN_PING, LAN_PING_EVERY, LAN_SCAN_PORTS

VENDOR_FILE = "/usr/share/nmap/nmap-mac-prefixes"
VENDOR_ALIAS = {
    "Micro-Star": "MSI",
    "Hon Hai": "Foxconn",
    "Cloud Network Technology": "Foxconn",
    "Hewlett Packard": "HP",
    "Hewlett-Packard": "HP",
    "Raspberry Pi": "Raspberry Pi",
    "Amazon Technologies": "Amazon",
    "Intel Corporate": "Intel",
    "Texas Instruments": "TI",
    "Murata Manufacturing": "Murata",
    "Universal Global Scientific": "USI",
}
SWEEP_MAX = 1024
NMAP_TIMEOUT = 300.0


def hexip(h):
    return socket.inet_ntoa(struct.pack("<I", int(h, 16)))


def default_subnet():
    """(IPv4Network, iface, gateway ip) for the default route's interface, or None"""
    try:
        with open("/proc/net/route") as f:
            rows = [line.split() for line in f.read().splitlines()[1:]]
        gw = next(((r[0], hexip(r[2])) for r in rows if len(r) > 7 and r[1] == "00000000" and int(r[3], 16) & 2), None)
        if gw is None:
            return None
        for r in rows:
            if len(r) > 7 and r[0] == gw[0] and r[1] != "00000000" and int(r[2], 16) == 0 and int(r[7], 16):
                return ipaddress.IPv4Network(f"{hexip(r[1])}/{hexip(r[7])}", strict=False), gw[0], gw[1]
    except (OSError, ValueError, IndexError):
        pass
    return None


def parse_arp(text):
    """/proc/net/arp -> {ip: (mac, iface)} for complete entries (flag 0x2); incomplete ones stopped answering"""
    out = {}
    for line in text.splitlines()[1:]:
        f = line.split()
        if len(f) >= 6 and int(f[2], 16) & 2 and f[3] != "00:00:00:00:00:00":
            out[f[0]] = (f[3], f[5])
    return out


def parse_ping(text):
    m = re.search(r"time[=<]\s*([\d.]+)\s*ms", text)
    return float(m.group(1)) if m else None


def parse_sweep(text):
    """nmap -sn -oG - -> [ip] that answered"""
    return re.findall(r"^Host:\s+(\S+)\s.*Status:\s+Up", text, re.M)


def parse_ports(text):
    """nmap -oG - port scan -> [(port, proto, service)] open ones"""
    out = []
    for m in re.finditer(r"Ports:\s+([^\t\n]*)", text):
        for field in m.group(1).split(", "):
            p = field.split("/")
            if len(p) >= 5 and p[1] == "open":
                out.append((int(p[0]), p[2], p[4] or "?"))
    return sorted(out)


def is_private_mac(mac):
    """randomized ("private wifi address") macs set the locally-administered bit: phones, mostly"""
    try:
        return bool(int(mac.split(":")[0], 16) & 2)
    except (ValueError, AttributeError):
        return False


def short_vendor(v):
    for k, short in VENDOR_ALIAS.items():
        if v.startswith(k):
            return short
    return v.split()[0].strip(",.") if v.split() else v


def load_vendors(path=VENDOR_FILE):
    """{hex prefix: vendor}; prefixes are 6, 7 or 9 hex digits (ieee MA-L / MA-M / MA-S blocks)"""
    out = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line[:1] != "#" and " " in line:
                    k, v = line.rstrip("\n").split(" ", 1)
                    out[k.upper()] = v
    except OSError:
        pass
    return out


def vendor_of(mac, table):
    h = mac.replace(":", "").upper()
    for n in (9, 7, 6):
        if h[:n] in table:
            return short_vendor(table[h[:n]])
    return None


def _dns_name(buf, i):
    """read a (possibly compressed) dns name at i -> (name, index after it)"""
    labels, end, hops = [], None, 0
    while hops < 32:
        n = buf[i]
        if n & 0xC0 == 0xC0:
            end = i + 2 if end is None else end
            i, hops = ((n & 0x3F) << 8) | buf[i + 1], hops + 1
            continue
        if n == 0:
            return ".".join(labels), (i + 1 if end is None else end)
        labels.append(buf[i + 1 : i + 1 + n].decode("utf-8", "replace"))
        i += 1 + n
    raise ValueError("dns name loop")


def mdns_reverse(ip, timeout=1.0):
    """ask the lan who 10.0.0.5 is over multicast dns (one query, from an ephemeral port, so whoever
    owns it answers us directly). apple gear, linux with avahi, printers and many tvs answer"""
    qname = ".".join(reversed(ip.split("."))) + ".in-addr.arpa"
    q = (
        struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0)
        + b"".join(bytes([len(p)]) + p.encode() for p in qname.split("."))
        + b"\0"
        + struct.pack(">HH", 12, 0x8001)
    )
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.sendto(q, ("224.0.0.251", 5353))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            buf, _ = s.recvfrom(4096)
            qd, an = struct.unpack(">HH", buf[4:8])
            i = 12
            for _ in range(qd):
                i = _dns_name(buf, i)[1] + 4
            for _ in range(an + struct.unpack(">H", buf[8:10])[0] + struct.unpack(">H", buf[10:12])[0]):
                name, i = _dns_name(buf, i)
                typ, _, _, ln = struct.unpack(">HHIH", buf[i : i + 10])
                if typ == 12 and name.lower() == qname:
                    return _dns_name(buf, i + 10)[0].rstrip(".") or None
                i += 10 + ln
    except (OSError, ValueError, IndexError, struct.error):
        pass
    finally:
        s.close()
    return None


def netbios_name(ip, timeout=1.0, port=137):
    """a NetBIOS node status query (one udp packet to port 137): windows and samba machines say their name"""
    star = b"*" + b"\0" * 15
    enc = bytes(c for b in star for c in (0x41 + (b >> 4), 0x41 + (b & 0xF)))
    q = struct.pack(">HHHHHH", 0x0B5D, 0, 1, 0, 0, 0) + b"\x20" + enc + b"\0" + struct.pack(">HH", 0x21, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.sendto(q, (ip, port))
        buf, _ = s.recvfrom(2048)
        i = 12 + 34 + 10
        for k in range(buf[i]):
            e = buf[i + 1 + 18 * k : i + 19 + 18 * k]
            flags = struct.unpack(">H", e[16:18])[0]
            if e[15] == 0 and not flags & 0x8000:
                return e[:15].decode("ascii", "replace").strip() or None
    except (OSError, IndexError, struct.error):
        pass
    finally:
        s.close()
    return None


class LanMon:
    """the devices next to you. sampled only while the network view is open.
    threads: ping, name and nmap jobs run in the background and write to `devices` (the sweep adds
    entries), so the main thread only ever loops over a snapshot of it (list(...))"""

    def __init__(self):
        self.has_ping = shutil.which("ping") is not None
        self.has_nmap = shutil.which("nmap") is not None
        self.subnet = self.iface = self.gateway = None
        self.devices = {}
        self.notes = queue.Queue()
        self.self_ips = set()
        self.results = queue.Queue()
        self.sweeping = False
        self._pq = queue.Queue()
        self._ppending = set()
        self._pthreads = []
        self.vendors = None
        self._nq = queue.Queue()
        self._nthread = None
        self._last = -1e9

    def read_subnet(self):
        return default_subnet()

    def read_neighbours(self):
        try:
            with open("/proc/net/arp") as f:
                return parse_arp(f.read())
        except OSError:
            return {}

    def ping_once(self, ip):
        try:
            r = subprocess.run(["ping", "-n", "-c", "1", "-W", "1", ip], capture_output=True, text=True, timeout=3)
            return parse_ping(r.stdout)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def read_vendors(self):
        return load_vendors()

    def mdns_name(self, ip):
        return mdns_reverse(ip)

    def netbios(self, ip):
        return netbios_name(ip)

    def nmap(self, args):
        try:
            return subprocess.run(["nmap", *args], capture_output=True, text=True, timeout=NMAP_TIMEOUT).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None

    def in_lan(self, ip):
        try:
            return self.subnet is not None and ipaddress.ip_address(ip) in self.subnet
        except ValueError:
            return False

    def sample(self, now):
        if now - self._last < 1.0:
            return
        self._last = now
        sub = self.read_subnet()
        if sub:
            self.subnet, self.iface, self.gateway = sub
        neigh = self.read_neighbours()
        gw_mac = neigh.get(self.gateway, (None,))[0]
        for ip, (mac, _iface) in neigh.items():
            if self.in_lan(ip) and ip not in self.self_ips and (ip == self.gateway or mac != gw_mac):
                self._see(ip, now)["mac"] = mac
        if self._nthread is None:
            self._nthread = threading.Thread(target=self._name_worker, daemon=True)
            self._nthread.start()
        for ip, d in list(self.devices.items()):
            if d["mac"] and d["vendor"] is None and self.vendors is not None:
                d["vendor"] = vendor_of(d["mac"], self.vendors) or ""
            if LAN_NAMES and now - d["mdns_t"] >= LAN_NAME_EVERY:
                d["mdns_t"] = now
                self._nq.put(ip)
        for ip in [ip for ip, d in list(self.devices.items()) if now - d["seen"] > LAN_KEEP]:
            del self.devices[ip]
        if LAN_PING and self.has_ping:
            for ip, d in list(self.devices.items()):
                if now - d["pinged"] >= LAN_PING_EVERY and ip not in self._ppending:
                    self._ppending.add(ip)
                    self._pq.put(ip)
            while len(self._pthreads) < min(2, len(self._ppending)):
                t = threading.Thread(target=self._ping_worker, daemon=True)
                t.start()
                self._pthreads.append(t)

    def _see(self, ip, now):
        d = self.devices.setdefault(
            ip,
            {
                "mac": None,
                "seen": now,
                "rtt": None,
                "pinged": -1e9,
                "pings": collections.deque(maxlen=6),
                "ports": None,
                "scan": None,
                "vendor": None,
                "mdns": None,
                "mdns_t": -1e9,
                "nb": None,
            },
        )
        d["seen"] = now
        return d

    def _ping_worker(self):
        while True:
            ip = self._pq.get()
            rtt = self.ping_once(ip)
            d = self.devices.get(ip)
            if d is not None:
                d["pinged"] = time.monotonic()
                d["pings"].append(rtt)
                got = [p for p in d["pings"] if p is not None]
                d["rtt"] = min(got) if got else None
                if rtt is not None:
                    d["seen"] = d["pinged"]
            self._ppending.discard(ip)

    def _name_worker(self):
        self.vendors = self.read_vendors()
        while True:
            ip = self._nq.get()
            name = self.mdns_name(ip)
            d = self.devices.get(ip)
            if d is not None and name:
                d["mdns"] = name
                d["seen"] = time.monotonic()

    def label_of(self, ip, rdns=None):
        """the best name we have for a device: what it calls itself (mdns, then netbios), what your
        dns calls it, then its maker. the last octet stays on the guesses so two Samsungs differ"""
        d = self.devices.get(ip) or {}
        for name in (d.get("mdns"), d.get("nb"), rdns):
            if name and name != "_gateway":
                return name
        octet = "." + ip.rsplit(".", 1)[-1]
        if d.get("vendor"):
            return f"{d['vendor']} {octet}"
        if d.get("mac") and is_private_mac(d["mac"]):
            return f"private {octet}"
        return ip

    def sweep_target(self):
        """the subnet a sweep would cover, or a reason it won't"""
        if not self.has_nmap:
            return None, "nmap isn't installed"
        if self.subnet is None:
            return None, "no local subnet found (no default route?)"
        if self.subnet.num_addresses > SWEEP_MAX:
            return None, f"{self.subnet} is {self.subnet.num_addresses} addresses - too big to sweep politely"
        if self.sweeping:
            return None, "already sweeping"
        return self.subnet, None

    def sweep(self):
        self.sweeping = True
        net = str(self.subnet)

        def job():
            out = self.nmap(["-sn", "-n", "-oG", "-", net])
            now = time.monotonic()
            hits = [ip for ip in parse_sweep(out or "") if self.in_lan(ip) and ip not in self.self_ips]
            neigh = self.read_neighbours()
            gw_mac = neigh.get(self.gateway, (None,))[0]
            found = [ip for ip in hits if ip in neigh and (ip == self.gateway or neigh[ip][0] != gw_mac)]
            phantoms = [ip for ip in hits if ip not in found]
            new = [ip for ip in found if ip not in self.devices]
            for ip in found:
                self._see(ip, now)["mac"] = neigh[ip][0]
            with concurrent.futures.ThreadPoolExecutor(8) as pool:
                for ip, nb in zip(found, pool.map(self.netbios, found)):
                    if nb and ip in self.devices:
                        self.devices[ip]["nb"] = nb
            self.sweeping = False
            if out is not None:
                self.results.put(("sweep", net, found, new, phantoms))
            ghost = f", {len(phantoms)} unconfirmed" if phantoms else ""
            self.notes.put(
                f"sweep of {net}: {len(found)} device{'s' if len(found) != 1 else ''} up{ghost}"
                if out is not None
                else f"sweep of {net} failed"
            )

        threading.Thread(target=job, daemon=True).start()

    def scan(self, ip):
        d = self._see(ip, time.monotonic())
        d["scan"] = "running"

        def job():
            out = self.nmap(["-Pn", "-n", "-T2", "--top-ports", str(LAN_SCAN_PORTS), "--open", "-oG", "-", ip])
            if out is None:
                d["scan"] = "failed"
                self.results.put(("scan", ip, None))
                self.notes.put(f"port scan of {ip} failed")
                return
            d["ports"], d["scan"] = parse_ports(out), "done"
            self.results.put(("scan", ip, d["ports"]))
            n = len(d["ports"])
            self.notes.put(f"{ip}: {n} open port{'s' if n != 1 else ''} in the top {LAN_SCAN_PORTS}")

        threading.Thread(target=job, daemon=True).start()
