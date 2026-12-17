"""write a small .mmdb (MaxMind DB format) for tests: an ipv6 search tree with ipv4 under ::/96, the
way DB-IP and GeoLite2 ship theirs, and records built from plain dicts.

    write(path, {"203.0.113.0/24": {"country": {"iso_code": "NL"}}, ...}, "Test-City")

like the real ones, it stores a repeated string once and points at it, and it can write 24- or
28-bit records - so a reader that gets those wrong fails here too
"""

import ipaddress
import struct
import time

MARKER = b"\xab\xcd\xefMaxMind.com"


def _ctrl(kind, size):
    if kind <= 7:
        first, ext = kind << 5, b""
    else:
        first, ext = 0, bytes([kind - 7])
    if size < 29:
        return bytes([first | size]) + ext
    if size < 285:
        return bytes([first | 29]) + ext + bytes([size - 29])
    if size < 65821:
        return bytes([first | 30]) + ext + (size - 285).to_bytes(2, "big")
    return bytes([first | 31]) + ext + (size - 65821).to_bytes(3, "big")


def pointer(p):
    if p < 2048:
        return bytes([0x20 | (p >> 8), p & 0xFF])
    p -= 2048
    return bytes([0x28 | (p >> 16), (p >> 8) & 0xFF, p & 0xFF])


class Data:
    """the data section, with every string after its first appearance stored as a pointer"""

    def __init__(self):
        self.buf, self.seen = b"", {}

    def add(self, v):
        at = len(self.buf)
        self.buf += self.enc(v, at)
        return at

    def enc(self, v, at):
        if isinstance(v, str) and v in self.seen:
            return pointer(self.seen[v])
        if isinstance(v, str):
            self.seen[v] = at
        if isinstance(v, dict):
            out = _ctrl(7, len(v))
            for k, x in v.items():
                out += self.enc(k, at + len(out))
                out += self.enc(x, at + len(out))
            return out
        if isinstance(v, list):
            out = _ctrl(11, len(v))
            for x in v:
                out += self.enc(x, at + len(out))
            return out
        return enc(v)


def enc(v):
    if isinstance(v, bool):
        return _ctrl(14, int(v))
    if isinstance(v, str):
        b = v.encode()
        return _ctrl(2, len(b)) + b
    if isinstance(v, float):
        return _ctrl(3, 8) + struct.pack(">d", v)
    if isinstance(v, int):
        b = v.to_bytes(max(1, (v.bit_length() + 7) // 8), "big") if v else b""
        kind = 6 if v < 1 << 32 else 9
        return _ctrl(kind, len(b)) + b
    if isinstance(v, dict):
        return _ctrl(7, len(v)) + b"".join(enc(k) + enc(x) for k, x in v.items())
    if isinstance(v, list):
        return _ctrl(11, len(v)) + b"".join(enc(x) for x in v)
    raise TypeError(type(v))


def write(path, records, kind="Test", record_size=24):
    nodes = [[None, None]]
    data, offsets = Data(), []
    for net, rec in records.items():
        offsets.append(data.add(rec))
        n = ipaddress.ip_network(net)
        if n.version == 4:
            bits, plen = int(n.network_address), 96 + n.prefixlen
        else:
            bits, plen = int(n.network_address), n.prefixlen
        node = 0
        for i in range(plen):
            bit = (bits >> (127 - i)) & 1 if n.version == 6 else (0 if i < 96 else (bits >> (127 - i)) & 1)
            if i == plen - 1:
                nodes[node][bit] = ("data", len(offsets) - 1)
            else:
                if not isinstance(nodes[node][bit], int):
                    nodes.append([None, None])
                    nodes[node][bit] = len(nodes) - 1
                node = nodes[node][bit]
    count = len(nodes)

    def value(r):
        if r is None:
            return count
        if isinstance(r, tuple):
            return count + 16 + offsets[r[1]]
        return r

    if record_size == 24:
        tree = b"".join(value(a).to_bytes(3, "big") + value(b).to_bytes(3, "big") for a, b in nodes)
    else:
        tree = b"".join(
            (value(a) & 0xFFFFFF).to_bytes(3, "big")
            + bytes([((value(a) >> 24) & 0xF) << 4 | ((value(b) >> 24) & 0xF)])
            + (value(b) & 0xFFFFFF).to_bytes(3, "big")
            for a, b in nodes
        )
    meta = {
        "node_count": count,
        "record_size": record_size,
        "ip_version": 6,
        "database_type": kind,
        "languages": ["en"],
        "binary_format_major_version": 2,
        "binary_format_minor_version": 0,
        "build_epoch": int(time.time()),
        "description": {"en": "akasha test database"},
    }
    with open(path, "wb") as f:
        f.write(tree + b"\0" * 16 + data.buf + MARKER + enc(meta))
