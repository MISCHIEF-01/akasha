"""
run akasha against a made-up network: 8 hosts behind one gateway + isp, branching across a few
backbones, with fixed rtts and rates. no real sockets, no real traceroute - deterministic, so the
network view can be tested anywhere. extra args pass through to akasha.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import ipaddress
import json
import time

import akasha.intel
import akasha.lan
import akasha.logs
import akasha.net

HOSTS = {
    "203.0.113.10": (9.0, [("10.20.0.1", 6.1), ("10.30.0.1", 8.0)], 120e3),
    "203.0.113.11": (11.0, [("10.20.0.1", 6.1), ("10.30.0.1", 8.0)], 4e3),
    "203.0.113.12": (25.0, [("10.20.0.1", 6.1), ("10.31.0.1", 18.0)], 30e3),
    "198.51.100.5": (38.0, [("10.21.0.1", 7.0), ("10.40.0.1", 22.0), ("10.41.0.1", 30.0)], 0),
    "198.51.100.6": (45.0, [("10.21.0.1", 7.0), ("10.40.0.1", 22.0), ("10.42.0.1", 33.0)], 900e3),
    "192.0.2.50": (4.0, [("10.22.0.1", 3.0)], 2e3),
    "192.0.2.51": (120.0, [("10.22.0.1", 3.0), ("10.50.0.1", 60.0), ("10.51.0.1", 90.0)], 15e3),
    "192.0.2.52": (230.0, [("10.22.0.1", 3.0), ("10.50.0.1", 60.0)], 0),
}
TRUNK = [("192.168.1.1", 0.4), ("100.64.0.1", 2.5)]

if os.environ.get("FAKENET") == "big":
    A, B, C = ("10.60.0.1", 1.9), ("10.61.0.1", 2.3), ("10.62.0.1", 4.4)
    HOSTS = {
        "203.0.113.20": (45.0, [A, ("10.70.0.1", 4.9), ("10.70.1.1", 20.0)], 42),
        "203.0.113.21": (28.0, [A, ("10.70.0.1", 4.9)], 0),
        "203.0.113.22": (25.0, [A, ("10.71.0.1", 4.6)], 0),
        "203.0.113.23": (4.0, [C], 175),
        "203.0.113.24": (4.0, [C, ("10.72.0.1", 6.0)], 0),
        "203.0.113.25": (35.0, [C, ("10.73.0.1", 9.0), ("10.73.1.1", 30.0)], 0),
        "203.0.113.26": (29.0, [C, ("10.74.0.1", 7.5)], 0),
        "198.51.100.30": (26.0, [B, ("10.80.0.1", 3.0)], 54),
        "198.51.100.31": (6.0, [B, ("10.80.0.1", 3.0), ("10.81.0.1", 6.1)], 0),
        "198.51.100.32": (61.0, [B, ("10.82.0.1", 6.6), ("10.83.0.1", 40.0)], 0),
        "198.51.100.33": (None, [B, ("10.82.0.1", 6.6), ("10.84.0.1", 12.0)], 0),
        "198.51.100.34": (12.0, [B, ("10.85.0.1", 2.1), ("10.84.0.1", 12.0)], 0),
        "198.51.100.35": (14.0, [A, ("10.71.0.1", 4.6), ("10.75.0.1", 11.0)], 0),
        "192.0.2.60": (90.0, [C, ("10.73.0.1", 9.0), ("10.76.0.1", 70.0)], 0),
        "192.0.2.61": (2.8, [A], 0),
        "192.168.1.36": (14.0, [], 24e3),
    }


def fake_sample(self, pids, now):
    pid = min(pids)
    self.local_ips = {"127.0.0.1", "::1"}
    self.conns = [
        {
            "kind": "remote",
            "pid": pid,
            "proto": "tcp",
            "state": "ESTAB",
            "lip": "192.168.1.20",
            "lport": 40000 + i,
            "rip": ip,
            "rport": 443,
            "tx": rate * 0.05,
            "rx": rate,
            "rtt": rtt,
            "sent": 1000,
            "recvd": 50000,
            "retrans": 0,
        }
        for i, (ip, (rtt, _, rate)) in enumerate(HOSTS.items())
    ]


LAN = {}
SWEEP_ONLY = {}
PORTS = {"192.168.1.40": [(22, "ssh"), (80, "http"), (8080, "http-proxy")]}
MACS = {
    "192.168.1.1": "3c:82:c0:00:00:01",
    "192.168.1.36": "20:0d:3d:00:00:36",
    "192.168.1.40": "7c:64:56:00:00:40",
    "192.168.1.41": "2c:f0:5d:00:00:41",
    "192.168.1.42": "82:7e:2d:00:00:42",
    "192.168.1.50": "50:bb:b5:00:00:50",
    "192.168.1.77": "44:fa:66:00:00:77",
    "192.168.1.88": "7c:64:56:00:00:88",
}
VENDORS = {
    "3C82C0": "Vantiva USA",
    "200D3D": "Quectel Wireless Solutions",
    "7C6456": "Samsung Electronics",
    "2CF05D": "Micro-Star Intl",
    "50BBB5": "AzureWave Technology",
    "44FA66": "Cloud Network Technology Singapore",
}
MDNS = {"192.168.1.40": "living-room-tv.local"}
NETBIOS = {"192.168.1.41": "GAMING-PC"}
if os.environ.get("FAKENET") == "big":
    LAN = {
        "192.168.1.1": 0.4,
        "192.168.1.36": 0.8,
        "192.168.1.40": 0.6,
        "192.168.1.41": 2.2,
        "192.168.1.42": 5.0,
        "192.168.1.50": None,
    }
    SWEEP_ONLY = {"192.168.1.77": 1.5}
SLEEPY, PHANTOM, PROXY = "192.168.1.88", "192.168.1.99", "192.168.1.98"
_brief = {}


def fake_nmap(self, args):
    log = os.environ.get("FAKENET_NMAP_LOG")
    if log:
        with open(log, "a") as f:
            f.write(" ".join(args) + "\n")
    if "-sn" in args:
        for ip, ms in SWEEP_ONLY.items():
            LAN[ip] = ms
        if os.environ.get("FAKENET") == "big":
            _brief[SLEEPY] = time.time() + 4
            return "".join(f"Host: {ip} ()\tStatus: Up\n" for ip in [*LAN, SLEEPY, PHANTOM, PROXY])
        return "".join(f"Host: {ip} ()\tStatus: Up\n" for ip in LAN)
    ip = args[-1]
    ports = ", ".join(f"{p}/open/tcp//{svc}///" for p, svc in PORTS.get(ip, []))
    return f"Host: {ip} ()\tStatus: Up\nHost: {ip} ()\tPorts: {ports}\tIgnored State: closed (47)\n"


akasha.lan.LanMon.read_subnet = lambda self: (ipaddress.IPv4Network("192.168.1.0/24"), "eth0", "192.168.1.1")


def fake_neighbours(self):
    out = {ip: (MACS[ip], "eth0") for ip in LAN}
    out.update({ip: (MACS[ip], "eth0") for ip, until in _brief.items() if time.time() < until})
    if os.environ.get("FAKENET") == "big" and "192.168.1.1" in out:
        out[PROXY] = out["192.168.1.1"]
    return out


akasha.lan.LanMon.read_neighbours = fake_neighbours
akasha.lan.LanMon.read_vendors = lambda self: VENDORS
akasha.lan.LanMon.mdns_name = lambda self, ip: MDNS.get(ip)
akasha.lan.LanMon.netbios = lambda self, ip: NETBIOS.get(ip)
akasha.lan.LanMon.ping_once = lambda self, ip: LAN.get(ip)
akasha.lan.LanMon.nmap = fake_nmap
_init = akasha.lan.LanMon.__init__


def _fake_init(self):
    _init(self)
    self.has_ping = self.has_nmap = True


akasha.lan.LanMon.__init__ = _fake_init
akasha.net.NetMon.sample = fake_sample
akasha.net.NetMon.name_of = lambda self, ip: None

CYMRU = {
    "203.0.113.20": "64500 | 203.0.113.0/24 | NL | ripe | 2010-04-01",
    "198.51.100.30": "64501 | 198.51.100.0/24 | JP | apnic | 2012-06-01",
}
RDAP = {"net": "EXAMPLE-NET", "owner": "Example Hosting B.V.", "range": "203.0.113.0/24", "registered": "2010-04-01",
        "abuse": "abuse@example.net"}  # fmt: skip
IDB = {"ports": [22, 443], "hostnames": [], "tags": ["cdn"], "vulns": ["CVE-2023-0001"], "cpes": []}


def _logged(kind, fn):
    def call(self, ip):
        log = os.environ.get("FAKEINTEL_LOG")
        if log:
            with open(log, "a") as f:
                f.write(f"{kind} {ip}\n")
        return fn(ip)

    return call


def _cymru(ip):
    if ip not in CYMRU:
        return {}
    asn = CYMRU[ip].split()[0]
    return akasha.intel.parse_cymru(CYMRU[ip], f"{asn} | XX | ripe | 2010-01-01 | EXAMPLE-AS{asn} - Example Net, XX")


akasha.intel.IntelMon.cymru = _logged("cymru", _cymru)
akasha.intel.IntelMon.rdap = _logged("rdap", lambda ip: dict(RDAP) if ip.startswith("203.0.113.") else {})
akasha.intel.IntelMon.internetdb = _logged("idb", lambda ip: dict(IDB) if ip == "203.0.113.20" else {})
akasha.intel.IntelMon.legacy_cc = lambda self, ip: None
FACILITIES = {"data": [{"address1": "910 15th Street", "city": "Denver", "state": "CO", "country": "US",
                        "latitude": 39.7473, "longitude": -104.9950}]}  # fmt: skip


def _peeringdb(self):
    log = os.environ.get("FAKEINTEL_LOG")
    if log:
        with open(log, "a") as f:
            f.write("pdb -\n")
    return akasha.intel.facilities.rows_of(json.dumps(FACILITIES)) if os.environ.get("FAKEINTEL") else None


akasha.intel.IntelMon.peeringdb = _peeringdb
akasha.intel.IntelMon.geo_dirs = lambda self: []
if os.environ.get("FAKEINTEL"):
    import tempfile

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from mmdbwrite import write

    _geo = tempfile.mkdtemp()
    write(
        os.path.join(_geo, "test-city.mmdb"),
        {
            "203.0.113.20/32": {
                "country": {"iso_code": "NL"},
                "city": {"names": {"en": "Amsterdam"}},
                "subdivisions": [{"names": {"en": "North Holland"}}],
            }
        },
        "Test-City",
    )
    akasha.intel.IntelMon.geo_dirs = lambda self: [_geo]
    _private = ("10.", "100.64.", "127.", "192.168.")
    akasha.intel.IntelMon.eligible = lambda self, ip: not ip.startswith(_private) and ":" not in ip
    HOP_NAMES = {
        "10.70.0.1": "be-7.santaclara.ca.ibone.example.net",
        "10.62.0.1": "ae-2.cs01.910fifteenth.co.ibone.example.net",
    }
    akasha.net.NetMon.name_of = lambda self, ip: HOP_NAMES.get(ip)


ASKED = {}


def fake_trace(self, ip):
    if ip not in HOSTS:
        return None
    hops = [(ip, HOSTS[ip][0])] if ip.startswith("192.168.") else TRUNK + HOSTS[ip][1]
    asked = ASKED.setdefault(ip, time.monotonic())
    if ip not in self.traces and time.monotonic() - asked > 3:
        self.traces[ip] = (time.monotonic(), hops)
    return hops


akasha.net.NetMon.trace_of = fake_trace
T0 = time.monotonic()

if os.environ.get("FAKENET_EVENTS"):
    _sample = fake_sample

    def fake_sample(self, pids, now):
        _sample(self, pids, now)
        age = time.monotonic() - T0
        if 6 <= age < 12:
            self.conns.append(dict(self.conns[0], rip="203.0.113.99", lport=49999, rport=8443, rtt=30.0))
            self.conns.append(dict(self.conns[0], rip="2001:db8::5", lport=49998, rport=443, rtt=30.0))
            self.conns.append(
                dict(
                    self.conns[0], pid=os.getpid(), rip="203.0.113.98", lport=49997, rport=33438, proto="udp", rtt=None
                )
            )
        if age >= 9:
            for c in self.conns:
                if c["rip"] == "203.0.113.23":
                    c["rtt"] = 80.0

    akasha.net.NetMon.sample = fake_sample

NOW = time.time()
SYSLOG = [
    (6, "device (eth0): state change: ip-config -> activated (reason 'none', managed-type: 'full')"),
    (6, "device (wlan0): set-hw-addr: set MAC address to DE:8B:3F:03:A5:0E (scanning)"),
    (6, "dhcp4 (eth0): state changed new lease, address=192.168.1.20, acd pending"),
    (6, "device (wlan0): supplicant interface state: inactive -> disconnected"),
    (6, "dhcp4 (eth0): state changed new lease, address=192.168.1.20, acd pending"),
]


def follow_netsys(self):
    for i, (prio, msg) in enumerate(SYSLOG):
        yield NOW - 300 + i, prio, msg, 900, "NetworkManager", "net"
    while True:
        time.sleep(3600)


def follow_kernel(self):
    yield NOW - 310, 6, "r8169 0000:04:00.0 eth0: Link is Up - 1Gbps/Full - flow control rx/tx", None, None, "kernel"
    yield NOW - 305, 6, "usb 1-2: new high-speed USB device number 5 using xhci_hcd", None, None, "kernel"
    while True:
        time.sleep(3600)


akasha.logs.LogMon.follow_netsys = follow_netsys
akasha.logs.LogMon.follow_kernel = follow_kernel
akasha.logs.ifaces = lambda: ["eth0", "wlan0"]

from akasha.__main__ import main  # noqa: E402

sys.argv = ["akasha"] + sys.argv[1:]
main()
