"""
who's behind a remote address: its network (asn and owner), where it is, and what's known about it.

offline first: MaxMind-format .mmdb databases (DB-IP lite or GeoLite2: city, country, asn) read with a
small stdlib reader, then the legacy GeoIP country database through geoiplookup. online, while
INTEL_ONLINE is on (I toggles): team cymru's ip-to-asn over plain dns for every public host and hop
(cheap: it's what labels need), and for whatever you select, its registry record over rdap and
shodan's internetdb (known ports, tags, cves). online answers are cached on disk for INTEL_TTL days.
private, carrier-nat, documentation and link-local addresses are never looked up anywhere.

carrier hotels (the buildings networks meet in) come from PeeringDB's facility list, which isn't
shipped: facilities.py fetches it once per machine, while online lookups are on, and caches it.

hops get one more chance at a location: backbone routers usually say where they are in their
reverse-dns names (be-36011-cs01.denver.co.ibone.comcast.net), and failing that, their latency puts
a ceiling on how far away they can be.
"""

import atexit
import collections
import functools
import gzip
import ipaddress
import json
import math
import mmap
import os
import queue
import random
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request

from . import __version__, facilities
from .config import FACILITIES_TTL, GEO_DIRS, INTEL, INTEL_MAX_PER_MIN, INTEL_ONLINE, INTEL_TTL
from .lan import _dns_name

USER_AGENT = f"akasha/{__version__} (+https://github.com/MISCHIEF-01/akasha)"
RETRY = 300.0
SPACING = {"cymru": 0.05, "rdap": 1.0, "idb": 1.0, "pdb": 0.0}


class MMDB:
    """a read-only .mmdb reader: the binary search tree plus the data section decoder, nothing else"""

    MARKER = b"\xab\xcd\xefMaxMind.com"

    def __init__(self, path):
        with open(path, "rb") as f:
            self.buf = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        at = self.buf.rfind(self.MARKER)
        if at < 0:
            raise ValueError("not a maxmind db")
        meta_start = at + len(self.MARKER)
        self.meta, _ = self._decode(meta_start, meta_start)
        self.nodes = self.meta["node_count"]
        self.rsize = self.meta["record_size"]
        self.kind = self.meta.get("database_type", "")
        self.data_start = self.nodes * self.rsize // 4 + 16
        self.v4_start = 0
        if self.meta.get("ip_version") == 6:
            node = 0
            for _ in range(96):
                if node >= self.nodes:
                    break
                node = self._record(node, 0)
            self.v4_start = node

    def _record(self, node, bit):
        b, rs = self.buf, self.rsize
        if rs == 24:
            o = node * 6 + bit * 3
            return int.from_bytes(b[o : o + 3], "big")
        if rs == 28:
            o = node * 7
            if bit == 0:
                return ((b[o + 3] & 0xF0) << 20) | int.from_bytes(b[o : o + 3], "big")
            return ((b[o + 3] & 0x0F) << 24) | int.from_bytes(b[o + 4 : o + 7], "big")
        o = node * 8 + bit * 4
        return int.from_bytes(b[o : o + 4], "big")

    def lookup(self, ip):
        addr = ipaddress.ip_address(ip)
        if addr.version == 6 and self.meta.get("ip_version") == 4:
            return None
        bits, node = (32, self.v4_start) if addr.version == 4 else (128, 0)
        n = int(addr)
        for i in range(bits - 1, -1, -1):
            if node >= self.nodes:
                break
            node = self._record(node, (n >> i) & 1)
        if node == self.nodes or node < self.nodes:
            return None
        return self._decode(self.data_start + node - self.nodes - 16, self.data_start)[0]

    def _decode(self, o, base):
        """-> (value, offset after it). base: where pointers count from"""
        b = self.buf
        ctrl = b[o]
        o += 1
        kind = ctrl >> 5
        if kind == 1:
            ss, v = (ctrl >> 3) & 3, ctrl & 7
            if ss == 0:
                p, o = (v << 8) | b[o], o + 1
            elif ss == 1:
                p, o = ((v << 16) | int.from_bytes(b[o : o + 2], "big")) + 2048, o + 2
            elif ss == 2:
                p, o = ((v << 24) | int.from_bytes(b[o : o + 3], "big")) + 526336, o + 3
            else:
                p, o = int.from_bytes(b[o : o + 4], "big"), o + 4
            return self._decode(base + p, base)[0], o
        if kind == 0:
            kind, o = 7 + b[o], o + 1
        size = ctrl & 0x1F
        if size == 29:
            size, o = 29 + b[o], o + 1
        elif size == 30:
            size, o = 285 + int.from_bytes(b[o : o + 2], "big"), o + 2
        elif size == 31:
            size, o = 65821 + int.from_bytes(b[o : o + 3], "big"), o + 3
        if kind == 2:
            return b[o : o + size].decode("utf-8", "replace"), o + size
        if kind == 3:
            return struct.unpack(">d", b[o : o + 8])[0], o + 8
        if kind == 4:
            return bytes(b[o : o + size]), o + size
        if kind in (5, 6, 9, 10):
            return int.from_bytes(b[o : o + size], "big"), o + size
        if kind == 7:
            out = {}
            for _ in range(size):
                k, o = self._decode(o, base)
                out[k], o = self._decode(o, base)
            return out, o
        if kind == 8:
            return int.from_bytes(b[o : o + size], "big", signed=True), o + size
        if kind == 11:
            out = []
            for _ in range(size):
                v, o = self._decode(o, base)
                out.append(v)
            return out, o
        if kind == 14:
            return bool(size), o
        if kind == 15:
            return struct.unpack(">f", b[o : o + 4])[0], o + 4
        return None, o


def from_mmdb(rec):
    """the parts of a city / country / asn record we show"""
    out = {}
    if not isinstance(rec, dict):
        return out
    cc = (rec.get("country") or rec.get("registered_country") or {}).get("iso_code")
    if cc:
        out["cc"] = cc
    city = ((rec.get("city") or {}).get("names") or {}).get("en")
    if city:
        out["city"] = city
    sub = (rec.get("subdivisions") or [{}])[0]
    if sub.get("names", {}).get("en"):
        out["region"] = sub["names"]["en"]
    if sub.get("iso_code") and out.get("cc") == "US":
        out["state"] = sub["iso_code"]
    loc = rec.get("location") or {}
    if "latitude" in loc and "longitude" in loc:
        out["lat"], out["lon"] = loc["latitude"], loc["longitude"]
    if rec.get("autonomous_system_number"):
        out["asn"] = rec["autonomous_system_number"]
        out["as_name"] = rec.get("autonomous_system_organization")
    return out


def resolvers():
    out = []
    try:
        with open("/etc/resolv.conf") as f:
            for line in f:
                p = line.split()
                if len(p) >= 2 and p[0] == "nameserver":
                    out.append(p[1].split("%")[0])
    except OSError:
        pass
    return out or ["127.0.0.53"]


def dns_txt(name, timeout=2.0):
    """TXT records for a name, asked of your own resolver over udp. None if nobody answered"""
    qid = random.randrange(1 << 16)
    q = (
        struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
        + b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
        + b"\0"
        + struct.pack(">HH", 16, 1)
    )
    for server in resolvers()[:2]:
        fam = socket.AF_INET6 if ":" in server else socket.AF_INET
        s = socket.socket(fam, socket.SOCK_DGRAM)
        try:
            s.settimeout(timeout)
            s.sendto(q, (server, 53))
            buf, _ = s.recvfrom(4096)
            if struct.unpack(">H", buf[:2])[0] != qid:
                continue
            qd, an = struct.unpack(">HH", buf[4:8])
            i = 12
            for _ in range(qd):
                i = _dns_name(buf, i)[1] + 4
            out = []
            for _ in range(an):
                i = _dns_name(buf, i)[1]
                typ, _, _, ln = struct.unpack(">HHIH", buf[i : i + 10])
                rd, i = buf[i + 10 : i + 10 + ln], i + 10 + ln
                if typ == 16:
                    parts, j = [], 0
                    while j < len(rd):
                        parts.append(rd[j + 1 : j + 1 + rd[j]].decode("utf-8", "replace"))
                        j += 1 + rd[j]
                    out.append("".join(parts))
            return out
        except (OSError, ValueError, IndexError, struct.error):
            continue
        finally:
            s.close()
    return None


def cymru_name(ip):
    """the dns name team cymru answers an ip's origin on"""
    a = ipaddress.ip_address(ip)
    if a.version == 4:
        return ".".join(reversed(ip.split("."))) + ".origin.asn.cymru.com"
    return ".".join(reversed(a.exploded.replace(":", ""))) + ".origin6.asn.cymru.com"


def parse_cymru(origin, asname):
    """'13335 | 104.16.0.0/13 | US | arin | 2014-03-28' + '13335 | US | arin | 2010-07-14 | CLOUDFLARENET - ...'"""
    f = [x.strip() for x in origin.split("|")]
    out = {"asn": int(f[0].split()[0])} if f and f[0].split() and f[0].split()[0].isdigit() else {}
    if len(f) >= 5:
        out.update(prefix=f[1], cc=f[2] or None, registry=f[3], allocated=f[4] or None)
    if asname:
        g = [x.strip() for x in asname.split("|")]
        if len(g) >= 5:
            out["as_name"] = g[4].rsplit(",", 1)[0].strip()
    return out


def _vcard(ent, field):
    for item in (ent.get("vcardArray") or [None, []])[1]:
        if item and item[0] == field:
            return item[3] if isinstance(item[3], str) else " ".join(map(str, item[3]))
    return None


def parse_rdap(d):
    out = {"net": d.get("name"), "handle": d.get("handle"), "rcc": d.get("country")}
    cidrs = d.get("cidr0_cidrs") or []
    if cidrs:
        c = cidrs[0]
        out["range"] = f"{c.get('v4prefix') or c.get('v6prefix')}/{c.get('length')}"
    elif d.get("startAddress"):
        out["range"] = f"{d['startAddress']} - {d.get('endAddress', '?')}"
    for ev in d.get("events") or []:
        if ev.get("eventAction") == "registration":
            out["registered"] = (ev.get("eventDate") or "")[:10]
        elif ev.get("eventAction") == "last changed":
            out["changed"] = (ev.get("eventDate") or "")[:10]

    def walk(ents):
        for e in ents or []:
            roles = set(e.get("roles") or [])
            if "abuse" in roles and not out.get("abuse"):
                out["abuse"] = _vcard(e, "email")
            if roles & {"registrant", "administrative"} and not out.get("owner"):
                out["owner"] = _vcard(e, "fn")
            walk(e.get("entities"))

    walk(d.get("entities"))
    return {k: v for k, v in out.items() if v}


PLACES = {
    "910fifteenth": "Denver (910 15th St)",
    "1601milehigh": "Denver (Mile High)",
    "milehigh": "Denver (Mile High)",
    "nota": "Miami (NAP of the Americas)",
    "350ecermak": "Chicago (350 E Cermak)",
    "60hudson": "New York (60 Hudson St)",
    "111eighth": "New York (111 8th Ave)",
    "onewilshire": "Los Angeles (One Wilshire)",
    "1wilshire": "Los Angeles (One Wilshire)",
    "11greatoaks": "San Jose (11 Great Oaks)",
    "cosprings": "Colorado Springs",
    "coloradosprings": "Colorado Springs",
    "aurora": "Aurora",
    "boulder": "Boulder",
    "englewood": "Englewood",
    "fortcollins": "Fort Collins",
    "pueblo": "Pueblo",
    "sacramento": "Sacramento",
    "smf": "Sacramento",
    "sandiego": "San Diego",
    "austin": "Austin",
    "sanantonio": "San Antonio",
    "nashville": "Nashville",
    "bna": "Nashville",
    "pittsburgh": "Pittsburgh",
    "cleveland": "Cleveland",
    "columbus": "Columbus",
    "cmh": "Columbus",
    "indianapolis": "Indianapolis",
    "albuquerque": "Albuquerque",
    "abq": "Albuquerque",
    "denver": "Denver",
    "den": "Denver",
    "chicago": "Chicago",
    "chi": "Chicago",
    "ord": "Chicago",
    "dallas": "Dallas",
    "dfw": "Dallas",
    "dal": "Dallas",
    "houston": "Houston",
    "hou": "Houston",
    "iah": "Houston",
    "atlanta": "Atlanta",
    "atl": "Atlanta",
    "miami": "Miami",
    "mia": "Miami",
    "newyork": "New York",
    "nyc": "New York",
    "jfk": "New York",
    "ewr": "Newark",
    "newark": "Newark",
    "ashburn": "Ashburn",
    "ash": "Ashburn",
    "iad": "Ashburn",
    "washington": "Washington",
    "dca": "Washington",
    "boston": "Boston",
    "bos": "Boston",
    "philadelphia": "Philadelphia",
    "phl": "Philadelphia",
    "losangeles": "Los Angeles",
    "lax": "Los Angeles",
    "sanjose": "San Jose",
    "sjc": "San Jose",
    "sanfrancisco": "San Francisco",
    "sfo": "San Francisco",
    "paloalto": "Palo Alto",
    "pao": "Palo Alto",
    "seattle": "Seattle",
    "portland": "Portland",
    "pdx": "Portland",
    "phoenix": "Phoenix",
    "phx": "Phoenix",
    "saltlakecity": "Salt Lake City",
    "slc": "Salt Lake City",
    "lasvegas": "Las Vegas",
    "las": "Las Vegas",
    "kansascity": "Kansas City",
    "mci": "Kansas City",
    "minneapolis": "Minneapolis",
    "msp": "Minneapolis",
    "stlouis": "St. Louis",
    "stl": "St. Louis",
    "detroit": "Detroit",
    "dtw": "Detroit",
    "charlotte": "Charlotte",
    "clt": "Charlotte",
    "toronto": "Toronto",
    "yyz": "Toronto",
    "montreal": "Montreal",
    "yul": "Montreal",
    "vancouver": "Vancouver",
    "yvr": "Vancouver",
    "mexico": "Mexico City",
    "mex": "Mexico City",
    "saopaulo": "São Paulo",
    "gru": "São Paulo",
    "london": "London",
    "lon": "London",
    "ldn": "London",
    "lhr": "London",
    "manchester": "Manchester",
    "dublin": "Dublin",
    "dub": "Dublin",
    "amsterdam": "Amsterdam",
    "ams": "Amsterdam",
    "frankfurt": "Frankfurt",
    "fra": "Frankfurt",
    "paris": "Paris",
    "cdg": "Paris",
    "brussels": "Brussels",
    "bru": "Brussels",
    "madrid": "Madrid",
    "milan": "Milan",
    "mxp": "Milan",
    "zurich": "Zurich",
    "zrh": "Zurich",
    "vienna": "Vienna",
    "vie": "Vienna",
    "stockholm": "Stockholm",
    "arn": "Stockholm",
    "copenhagen": "Copenhagen",
    "cph": "Copenhagen",
    "oslo": "Oslo",
    "osl": "Oslo",
    "helsinki": "Helsinki",
    "hel": "Helsinki",
    "warsaw": "Warsaw",
    "waw": "Warsaw",
    "prague": "Prague",
    "prg": "Prague",
    "berlin": "Berlin",
    "munich": "Munich",
    "muc": "Munich",
    "hamburg": "Hamburg",
    "marseille": "Marseille",
    "mrs": "Marseille",
    "singapore": "Singapore",
    "hongkong": "Hong Kong",
    "hkg": "Hong Kong",
    "tokyo": "Tokyo",
    "tyo": "Tokyo",
    "nrt": "Tokyo",
    "osaka": "Osaka",
    "kix": "Osaka",
    "seoul": "Seoul",
    "icn": "Seoul",
    "sydney": "Sydney",
    "syd": "Sydney",
    "melbourne": "Melbourne",
    "mel": "Melbourne",
    "mumbai": "Mumbai",
    "bom": "Mumbai",
    "johannesburg": "Johannesburg",
    "jnb": "Johannesburg",
}


US_STATES = {
    "al": "Alabama", "ak": "Alaska", "az": "Arizona", "ar": "Arkansas", "ca": "California", "co": "Colorado",
    "ct": "Connecticut", "de": "Delaware", "dc": "D.C.", "fl": "Florida", "ga": "Georgia", "hi": "Hawaii",
    "id": "Idaho", "il": "Illinois", "in": "Indiana", "ia": "Iowa", "ks": "Kansas", "ky": "Kentucky",
    "la": "Louisiana", "me": "Maine", "md": "Maryland", "ma": "Massachusetts", "mi": "Michigan",
    "mn": "Minnesota", "ms": "Mississippi", "mo": "Missouri", "mt": "Montana", "ne": "Nebraska", "nv": "Nevada",
    "nh": "New Hampshire", "nj": "New Jersey", "nm": "New Mexico", "ny": "New York", "nc": "North Carolina",
    "nd": "North Dakota", "oh": "Ohio", "ok": "Oklahoma", "or": "Oregon", "pa": "Pennsylvania",
    "ri": "Rhode Island", "sc": "South Carolina", "sd": "South Dakota", "tn": "Tennessee", "tx": "Texas",
    "ut": "Utah", "vt": "Vermont", "va": "Virginia", "wa": "Washington", "wv": "West Virginia",
    "wi": "Wisconsin", "wy": "Wyoming",
}  # fmt: skip

CITY_NAMES = {
    "santaclara": "Santa Clara", "sanjose": "San Jose", "sanfrancisco": "San Francisco", "sandiego": "San Diego",
    "sanantonio": "San Antonio", "sanmateo": "San Mateo", "sanbernardino": "San Bernardino",
    "santaana": "Santa Ana", "santabarbara": "Santa Barbara", "santarosa": "Santa Rosa", "santacruz": "Santa Cruz",
    "santafe": "Santa Fe", "losangeles": "Los Angeles", "lasvegas": "Las Vegas", "lascruces": "Las Cruces",
    "newyork": "New York", "neworleans": "New Orleans", "newhaven": "New Haven", "newbrunswick": "New Brunswick",
    "saltlakecity": "Salt Lake City", "saltlake": "Salt Lake City", "kansascity": "Kansas City",
    "oklahomacity": "Oklahoma City", "jerseycity": "Jersey City", "redwoodcity": "Redwood City",
    "carsoncity": "Carson City", "rapidcity": "Rapid City", "iowacity": "Iowa City", "stlouis": "St. Louis",
    "saintlouis": "St. Louis", "stpaul": "St. Paul", "saintpaul": "St. Paul", "stpetersburg": "St. Petersburg",
    "fortworth": "Fort Worth", "fortlauderdale": "Fort Lauderdale", "fortcollins": "Fort Collins",
    "fortwayne": "Fort Wayne", "fortmyers": "Fort Myers", "coloradosprings": "Colorado Springs",
    "cosprings": "Colorado Springs", "palmsprings": "Palm Springs", "siouxfalls": "Sioux Falls",
    "grandrapids": "Grand Rapids", "cedarrapids": "Cedar Rapids", "batonrouge": "Baton Rouge",
    "littlerock": "Little Rock", "longbeach": "Long Beach", "virginiabeach": "Virginia Beach",
    "westpalmbeach": "West Palm Beach", "palmbeach": "Palm Beach", "mountainview": "Mountain View",
    "paloalto": "Palo Alto", "elpaso": "El Paso", "elsegundo": "El Segundo", "corpuschristi": "Corpus Christi",
    "desmoines": "Des Moines", "greenbay": "Green Bay", "anncarbor": "Ann Arbor", "annarbor": "Ann Arbor",
    "beverlyhills": "Beverly Hills", "culvercity": "Culver City", "losgatos": "Los Gatos",
    "southbend": "South Bend", "northlasvegas": "North Las Vegas", "winstonsalem": "Winston-Salem",
    "wilkesbarre": "Wilkes-Barre", "highpoint": "High Point", "overlandpark": "Overland Park",
    "lakecharles": "Lake Charles", "lakeforest": "Lake Forest", "silverspring": "Silver Spring",
    "collegestation": "College Station", "cherryhill": "Cherry Hill", "kingofprussia": "King of Prussia",
    "mcallen": "McAllen", "mckinney": "McKinney",
}  # fmt: skip

CLLI = {
    "dlls": "Dallas", "chcg": "Chicago", "lsan": "Los Angeles", "nycm": "New York", "dnvr": "Denver",
    "sttl": "Seattle", "snjs": "San Jose", "sntc": "Santa Clara", "snfc": "San Francisco", "plto": "Palo Alto",
    "atln": "Atlanta", "asbn": "Ashburn", "rstn": "Reston", "wash": "Washington", "miam": "Miami",
    "hstn": "Houston", "phnx": "Phoenix", "scrm": "Sacramento", "kscy": "Kansas City", "stls": "St. Louis",
    "mpls": "Minneapolis", "bstn": "Boston", "phla": "Philadelphia", "nwrk": "Newark", "clmb": "Columbus",
    "dtrt": "Detroit", "chrl": "Charlotte", "rlgh": "Raleigh", "nsvl": "Nashville", "orld": "Orlando",
    "tamp": "Tampa", "slkc": "Salt Lake City", "lsvg": "Las Vegas", "ptld": "Portland", "sndg": "San Diego",
    "snan": "San Antonio", "aust": "Austin", "albq": "Albuquerque", "omah": "Omaha", "cncn": "Cincinnati",
    "pitb": "Pittsburgh", "bltm": "Baltimore", "rcmd": "Richmond", "jcvl": "Jacksonville", "mmph": "Memphis",
    "lsvl": "Louisville", "milw": "Milwaukee", "indp": "Indianapolis", "okcy": "Oklahoma City", "elps": "El Paso",
    "tcsn": "Tucson", "frsn": "Fresno", "anhm": "Anaheim", "irvn": "Irvine", "enwd": "Englewood",
    "bldr": "Boulder", "clsp": "Colorado Springs", "cleb": "Cleveland",
}  # fmt: skip

ROLES = set(
    "core edge agg aggr border gw gateway rtr router bb ibone backbone cust customer static dynamic pool dsl "
    "cable res host ip net lag ae be xe et ge te po hu gi ten eth vlan mpls transit peer peering ix cr ar br "
    "pe ce rr mx ns dns mail www api cdn lb vpn fw sw access dist hub metro ear car bar xar rur cs ccr".split()
)


REGION_OF = {
    "Albuquerque": "NM", "Ashburn": "VA", "Atlanta": "GA", "Aurora": "CO", "Austin": "TX", "Boston": "MA",
    "Boulder": "CO", "Charlotte": "NC", "Chicago": "IL", "Cleveland": "OH", "Colorado Springs": "CO",
    "Columbus": "OH", "Dallas": "TX", "Denver": "CO", "Detroit": "MI", "Englewood": "CO", "Fort Collins": "CO",
    "Houston": "TX", "Indianapolis": "IN", "Kansas City": "MO", "Las Vegas": "NV", "Los Angeles": "CA",
    "Miami": "FL", "Minneapolis": "MN", "Nashville": "TN", "Newark": "NJ", "New York": "NY", "Palo Alto": "CA",
    "Philadelphia": "PA", "Phoenix": "AZ", "Pittsburgh": "PA", "Portland": "OR", "Pueblo": "CO",
    "Sacramento": "CA", "Salt Lake City": "UT", "San Antonio": "TX", "San Diego": "CA", "San Francisco": "CA",
    "San Jose": "CA", "Santa Clara": "CA", "Seattle": "WA", "St. Louis": "MO", "Washington": "DC",
    "Tampa": "FL", "Orlando": "FL", "Reston": "VA", "Raleigh": "NC", "Omaha": "NE", "Cincinnati": "OH",
    "Baltimore": "MD", "Richmond": "VA", "Jacksonville": "FL", "Memphis": "TN", "Louisville": "KY",
    "Milwaukee": "WI", "Oklahoma City": "OK", "El Paso": "TX", "Tucson": "AZ", "Fresno": "CA", "Anaheim": "CA",
    "Irvine": "CA", "Toronto": "CA", "Montreal": "CA", "Vancouver": "CA", "Mexico City": "MX",
    "São Paulo": "BR", "London": "GB", "Manchester": "GB", "Dublin": "IE", "Amsterdam": "NL",
    "Frankfurt": "DE", "Berlin": "DE", "Munich": "DE", "Hamburg": "DE", "Paris": "FR", "Marseille": "FR",
    "Brussels": "BE", "Madrid": "ES", "Milan": "IT", "Zurich": "CH", "Vienna": "AT", "Stockholm": "SE",
    "Copenhagen": "DK", "Oslo": "NO", "Helsinki": "FI", "Warsaw": "PL", "Prague": "CZ", "Singapore": "SG",
    "Hong Kong": "HK", "Tokyo": "JP", "Osaka": "JP", "Seoul": "KR", "Sydney": "AU", "Melbourne": "AU",
    "Mumbai": "IN", "Johannesburg": "ZA",
}  # fmt: skip


GAZ = {"a": {}, "c": {}, "f": {}, "loaded": False}


def load_gazetteer(path=None):
    """read the offline gazetteer once (a fraction of a second, on a background thread)"""
    if GAZ["loaded"]:
        return
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "places.tsv.gz")
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                r = line.rstrip("\n").split("\t")
                if r[0] == "a":
                    GAZ["a"][r[1]] = (r[2], r[3], r[4], float(r[5]), float(r[6]))
                elif r[0] == "c":
                    GAZ["c"].setdefault(r[1], []).append((r[2], r[3], r[4], float(r[5]), float(r[6]), int(r[7])))
    except (OSError, ValueError, IndexError):
        pass
    for rows in GAZ["c"].values():
        rows.sort(key=lambda c: -c[5])
    GAZ["loaded"] = True


def use_buildings(rows):
    """swap in a building list (the cache, or a fresh fetch); answers given without it are forgotten"""
    GAZ["f"] = rows
    _place_of_cached.cache_clear()


def _place(city, region, cc=None, lat=None, lon=None, building=None, where=None):
    long = where or city
    if region and region in {k.upper() for k in US_STATES} and not where:
        long = f"{city}, {US_STATES[region.lower()]}"
    return {"city": city, "region": region, "cc": cc or ("US" if region and len(region) == 2 and region.lower()
            in US_STATES else region), "lat": lat, "lon": lon, "building": building, "where": long}  # fmt: skip


def _city(name_key, state=None, min_pop=0):
    """a gazetteer city by its squashed name, in that us state if given (biggest first)"""
    for c in GAZ["c"].get(name_key, ()):
        if (state is None or c[1] == state.upper()) and c[5] >= min_pop:
            return _place(c[0], c[1], c[2], c[3], c[4])
    return None


def _coords(city, region):
    got = _city(re.sub(r"[^a-z0-9]", "", city.lower()), region if region and len(region) == 2 else None)
    return (got["lat"], got["lon"]) if got and got["region"] == region else (None, None)


def _decode(tok, state=None, kind=None):
    """one hostname token -> a place: a building, a curated name, a CLLI code, an airport code, a city"""
    word = tok if tok in PLACES else tok.rstrip("0123456789")
    if tok in GAZ["f"] and re.fullmatch(r"\d+[a-z]{3,}", tok):
        label, city, region, cc, lat, lon = GAZ["f"][tok]
        return _place(city, region, cc, lat, lon, building=label, where=f"{city} ({label})")
    if word in PLACES:
        name = PLACES[word]
        city = name.split(" (")[0]
        region = state.upper() if state else REGION_OF.get(city)
        lat, lon = _coords(city, region) if region else (None, None)
        if lat is None and word in GAZ["a"]:
            lat, lon = GAZ["a"][word][3:5]
        building = name[len(city) + 2 : -1] if " (" in name else None
        where = f"{name}, {US_STATES[state]}" if state else name
        return _place(city, region, None, lat, lon, building, where)
    m = re.fullmatch(r"([a-z]{4})([a-z]{2})[a-z0-9]{0,2}", tok)
    if m and m.group(1) in CLLI and m.group(2) in US_STATES:
        city, region = CLLI[m.group(1)], m.group(2).upper()
        return _place(city, region, "US", *_coords(city, region))
    code = TELIA.get(word) if kind == "telia" else None
    if code:
        return _decode(code, state)
    rule_says = kind in ("iata", "telia")
    plain = kind is None and word != tok and word not in WORDLIKE
    if len(word) == 3 and word in GAZ["a"] and (rule_says or plain):
        city, region, cc, lat, lon = GAZ["a"][word]
        return _place(city, region, cc, lat, lon)
    if kind == "city_state" or (kind is None and state):
        if state and len(word) >= 4 and word.isalpha() and word not in ROLES:
            return _city(word, state) or _place(CITY_NAMES.get(word) or word.capitalize(), state.upper(), "US")
        return None
    if kind == "city" or (kind is None and word != tok and len(word) >= 5 and word not in WORDLIKE):
        return _city(word, min_pop=100000)
    return None


WORDLIKE = set(
    "san sto man mil tor sea pit cos ind aus sat mem dev app web dns ntp log sql nas lab prd tst dmz lan wan "
    "srv mgt adm bkp bak cdn mta pop vip ops sec net com org mon bus car cab tel fax box hub kit".split()
)


RULES = {
    "comcast.net": (-5, "city_state", None),
    "charter.com": (-4, "clli", None),
    "level3.net": (-3, "city", None),
    "cogentco.com": (-4, "iata", None),
    "he.net": (-3, "iata", None),
    "zayo.com": (-5, "iata", None),
    "ntt.net": (-6, "clli", None),
    "gtt.net": (-4, "iata", "last"),
    "twelve99.net": (-4, "telia", "first"),
}
TELIA = {"nyk": "jfk", "ldn": "lhr", "sjo": "sjc", "dls": "dfw", "ash": "iad", "chi": "ord", "kbn": "cph",
         "hbg": "ham", "ffm": "fra", "prs": "cdg", "adm": "ams", "mlan": "mxp", "sto": "arn", "hls": "hel"}  # fmt: skip


def place_of(host):
    """where a router is, from its reverse-dns name, in the conventions carriers use. -> {"city",
    "region" (a us state or a country code), "cc", "lat", "lon", "building", "where" (the long form)},
    or None if it says nowhere it's sure of. (asked for every hop every frame: cached, but only once
    the gazetteer's in, so an answer from before it loaded doesn't stick)"""
    if not host or host.count(".") < 2:
        return None
    return _place_of_cached(host) if GAZ["loaded"] else _place_of(host)


@functools.lru_cache(maxsize=8192)
def _place_of_cached(host):
    return _place_of(host)


def _place_of(host):
    labels = host.lower().rstrip(".").split(".")
    for suffix, (i, kind, part) in RULES.items():
        if host.lower().endswith("." + suffix):
            if len(labels) < -i:
                return None
            tok = labels[i]
            tok = tok.split("-")[-1] if part == "last" else tok.split("-")[0] if part == "first" else tok
            nxt = labels[i + 1] if i + 1 < 0 else ""
            state = nxt if kind in ("city_state", "clli") and nxt in US_STATES else None
            return _decode(tok, state, "city_state" if kind == "city_state" else kind)
    toks = re.split(r"[.\-_]", host.lower())[:-1]
    for i, tok in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        state = nxt if len(nxt) == 2 and nxt in US_STATES and i > 0 else None
        got = _decode(tok, state)
        if got:
            return got
    return None


def distance_km(a, b):
    """great-circle distance between two (lat, lon)"""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(min(1.0, math.sqrt(h)))


def too_far(place, rtt, home):
    """hoiho's check: a place the speed of light rules out. home = (lat, lon, rtt to it): a hop can't
    be farther from home than light covers in its rtt, plus home's own uncertainty"""
    if not place or place.get("lat") is None or not home or rtt is None:
        return False
    d = distance_km((place["lat"], place["lon"]), home[:2])
    return d > reach_km(rtt) + reach_km(home[2]) + 150


def place_in_name(host):
    """the long form of place_of: 'Denver (910 15th St), Colorado'"""
    p = place_of(host)
    return p["where"] if p else None


def short_place(city=None, region=None, cc=None):
    """'Denver CO', 'Frankfurt DE', 'US' - what fits on a label"""
    if city:
        return f"{city} {region or cc}" if (region or cc) else city
    return cc


CORPORATE = set(
    "inc llc ltd limited corporation corp co company communications cable holdings international "
    "technologies technology services gmbh bv sa ag plc group lp".split()
)


def short_owner(as_name):
    """a network's name, short: 'COMCAST-7922 - Comcast Cable Communications, LLC' -> 'Comcast'"""
    if not as_name:
        return None
    name = as_name.split(" - ", 1)[-1].split(",")[0]
    words = [w for w in re.split(r"\s+", name.replace(".com", "")) if w]
    while len(words) > 1 and words[-1].lower().strip(".") in CORPORATE:
        words.pop()
    keep = []
    for w in words:
        if keep and w.lower().strip(".") in CORPORATE:
            break
        keep.append(w)
    return " ".join(keep[:2]) or None


def short_ip(ip):
    """an address short enough for a label: ipv4 whole, ipv6 by its tail ('…6812:2bf2')"""
    if ":" not in ip or len(ip) <= 14:
        return ip
    tail = ip[-10:]
    return "…" + tail[tail.index(":") + 1 :] if ":" in tail[:-1] else "…" + tail


FAR_MS = 20.0


def implausible_cc(cc, rtt, home_cc):
    """a country that's only a registry's word (where the address block was registered, not where
    the router is) can't be right if the router answers too fast to be abroad. the same check hoiho
    makes with the speed of light, without needing coordinates: home's own country is the reference"""
    return bool(cc and home_cc and cc != home_cc and rtt is not None and rtt < FAR_MS)


def reach_km(rtt):
    """how far away something can be, given its round-trip time: light in fiber covers ~200 km per ms
    one way, so ~100 km per ms of rtt"""
    return None if rtt is None else max(100, int(round(rtt * 100, -2)))


@functools.lru_cache(maxsize=4096)
def is_public(ip):
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def cache_path():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "akasha", "intel.json")


def human_bytes(n):
    for unit in ("B", "K", "M", "G"):
        if n < 1024 or unit == "G":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024


def cache_report():
    """akasha --intel: what attribution has kept on disk"""
    path = cache_path()
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return f"{path}: nothing cached\n{facilities_report()}"
    per = collections.Counter(svc for rec in data.values() for svc in rec)
    stamps = [v[0] for rec in data.values() for v in rec.values()]
    lines = [
        f"{path}: {human_bytes(os.path.getsize(path))}, {len(data)} addresses",
        f"  answers kept: {per['cymru']} asn (team cymru), {per['rdap']} registry (rdap), {per['idb']} shodan",
    ]
    if stamps:
        fmt = "%Y-%m-%d %H:%M"
        lines.append(
            f"  oldest {time.strftime(fmt, time.localtime(min(stamps)))}, newest "
            f"{time.strftime(fmt, time.localtime(max(stamps)))} (each kept {INTEL_TTL:g} days)"
        )
    lines.append(facilities_report())
    lines.append("  akasha --forget-intel deletes it")
    return "\n".join(lines)


def facilities_report():
    rows, age = facilities.load()
    if age is None:
        return f"{facilities.path()}: not fetched (peeringdb's building list, asked for once online lookups need it)"
    return (
        f"{facilities.path()}: {human_bytes(os.path.getsize(facilities.path()))}, {len(rows)} building names "
        f"from peeringdb, fetched {age / 86400:.0f} days ago (again after {FACILITIES_TTL:g})"
    )


def forget():
    """akasha --forget-intel: the answers and the building list"""
    out = []
    for path in (cache_path(), facilities.path()):
        try:
            os.remove(path)
            out.append(f"deleted {path}")
        except FileNotFoundError:
            out.append(f"{path}: nothing to delete")
        except OSError as e:
            out.append(f"couldn't delete {path}: {e}")
    return "\n".join(out)


class IntelMon:
    def __init__(self):
        self.on = INTEL
        self.online = INTEL_ONLINE
        self.local = {}
        self.remote = {}
        self.dbs = []
        self._lq, self._cq, self._dq = queue.Queue(), queue.Queue(), queue.Queue()
        self._asked = set()
        self._last = {}
        self._dirty, self._saved = False, 0.0
        self._started = False
        self.focus = None
        self.as_names = {}
        self.count = collections.Counter()
        self._recent = collections.deque()
        self.buildings_fresh = False

    def geo_dirs(self):
        return [os.path.expanduser(d) for d in GEO_DIRS]

    def legacy_cc(self, ip):
        """country from the legacy GeoIP database, through geoiplookup(6)"""
        tool = "geoiplookup6" if ":" in ip else "geoiplookup"
        if not shutil.which(tool):
            return None
        try:
            out = subprocess.run([tool, ip], capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r"Edition: ([A-Z0-9]{2}),", out)
        return m.group(1) if m and m.group(1) not in ("--", "A1", "A2", "O1") else None

    def cymru(self, ip):
        origin = dns_txt(cymru_name(ip))
        if origin is None:
            return None
        if not origin:
            return {}
        out = parse_cymru(origin[0], None)
        asn = out.get("asn")
        if asn and asn in self.as_names:
            out["as_name"] = self.as_names[asn]
        elif asn:
            names = dns_txt(f"AS{asn}.asn.cymru.com")
            if names:
                out.update(parse_cymru(origin[0], names[0]))
                self.as_names[asn] = out.get("as_name")
        return out

    def _get_json(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            return None
        except (OSError, ValueError):
            return None

    def rdap(self, ip):
        d = self._get_json(f"https://rdap.org/ip/{ip}")
        return None if d is None else parse_rdap(d)

    def internetdb(self, ip):
        d = self._get_json(f"https://internetdb.shodan.io/{ip}")
        if d is None:
            return None
        return {k: d.get(k) or [] for k in ("ports", "hostnames", "tags", "vulns", "cpes")} if d else {}

    def peeringdb(self):
        """PeeringDB's facility list (one request, a few MB) -> building rows, or None"""
        req = urllib.request.Request(facilities.URL, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return facilities.rows_of(r.read())
        except (OSError, ValueError):
            return None

    def eligible(self, ip):
        """public addresses only: never anything private, carrier-nat, link-local or documentation"""
        return is_public(ip)

    def cache_path(self):
        return cache_path()

    def cache_size(self):
        try:
            return os.path.getsize(self.cache_path())
        except OSError:
            return 0

    def summary(self):
        """what this session has asked, and what's on disk: 'this session 61 asn, 4 rdap, 4 shodan ·
        cache 13K, 61 addresses'"""
        c = self.count
        asked = f"{c['cymru']} asn, {c['rdap']} rdap, {c['idb']} shodan" if sum(c.values()) else "nothing yet"
        asked += ", 1 peeringdb" if c["pdb"] else ""
        held = f" ({c['held']} waited for the ceiling)" if c["held"] else ""
        return f"this session {asked}{held} · cache {human_bytes(self.cache_size())}, {len(self.remote)} addresses"

    def start(self):
        if self._started or not self.on:
            return
        self._started = True
        load_gazetteer()
        rows, age = facilities.load()
        use_buildings(rows)
        self.buildings_fresh = age is not None and age < FACILITIES_TTL * 86400
        try:
            with open(self.cache_path()) as f:
                cutoff = time.time() - INTEL_TTL * 86400
                for ip, rec in json.load(f).items():
                    kept = {k: tuple(v) for k, v in rec.items() if v[0] >= cutoff and v[1] is not None}
                    if kept:
                        self.remote[ip] = kept
                        cy = (kept.get("cymru") or (0, None))[1] or {}
                        if cy.get("asn") and cy.get("as_name"):
                            self.as_names[cy["asn"]] = cy["as_name"]
        except (OSError, ValueError, TypeError, IndexError):
            pass
        atexit.register(self.save)
        threading.Thread(target=self._local_worker, daemon=True).start()
        threading.Thread(target=self._online_worker, daemon=True).start()

    def save(self, force=True):
        if not self._dirty or (not force and time.monotonic() - self._saved < 30):
            return
        path = self.cache_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            snap = {ip: dict(rec) for ip, rec in list(self.remote.items())}
            with open(path + ".tmp", "w") as f:
                json.dump(snap, f)
            os.replace(path + ".tmp", path)
            self._dirty, self._saved = False, time.monotonic()
        except OSError:
            pass

    def _local_worker(self):
        for d in self.geo_dirs():
            try:
                names = sorted(os.listdir(d))
            except OSError:
                continue
            for n in names:
                if n.endswith(".mmdb"):
                    try:
                        self.dbs.append(MMDB(os.path.join(d, n)))
                    except (OSError, ValueError, KeyError, IndexError, struct.error):
                        pass
        while True:
            ip = self._lq.get()
            got = {}
            for db in self.dbs:
                try:
                    for k, v in from_mmdb(db.lookup(ip)).items():
                        got.setdefault(k, v)
                except (ValueError, IndexError, struct.error):
                    pass
            if "cc" not in got:
                cc = self.legacy_cc(ip)
                if cc:
                    got["cc"] = cc
            got["src"] = "local db" if self.dbs else "geoip" if got else None
            self.local[ip] = got

    def _online_worker(self):
        while True:
            try:
                svc, ip = self._dq.get_nowait()
                if ip != self.focus:
                    self._asked.discard((svc, ip))
                    continue
            except queue.Empty:
                try:
                    svc, ip = self._cq.get(timeout=0.5)
                except queue.Empty:
                    self.save(force=False)
                    continue
            if not self.online:
                self._asked.discard((svc, ip))
                continue
            wait = SPACING[svc] - (time.monotonic() - self._last.get(svc, 0.0))
            if wait > 0:
                time.sleep(wait)
            self._ceiling()
            self._last[svc] = time.monotonic()
            self.count[svc] += 1
            if svc == "pdb":
                self._fetch_buildings()
                continue
            fn = {"cymru": self.cymru, "rdap": self.rdap, "idb": self.internetdb}[svc]
            try:
                data = fn(ip)
            except Exception:
                data = None
            rec = dict(self.remote.get(ip, {}))
            rec[svc] = (time.time(), data)
            self.remote[ip] = rec
            if data is not None:
                self._dirty = True
            else:
                threading.Timer(RETRY, self._asked.discard, ((svc, ip),)).start()

    def _fetch_buildings(self):
        try:
            rows = self.peeringdb()
        except Exception:
            rows = None
        if not rows:
            threading.Timer(RETRY, self._asked.discard, (("pdb", ""),)).start()
            return
        try:
            facilities.save(rows)
        except OSError:
            pass
        use_buildings({r[1]: (r[2], r[3], r[4], r[5], float(r[6]), float(r[7])) for r in rows})
        self.buildings_fresh = True

    def _ceiling(self):
        """the hard limit: no more than INTEL_MAX_PER_MIN requests in any minute; past it, wait"""
        now = time.monotonic()
        while self._recent and now - self._recent[0] > 60:
            self._recent.popleft()
        if len(self._recent) >= max(1, INTEL_MAX_PER_MIN):
            self.count["held"] += 1
            time.sleep(max(0.0, 60 - (now - self._recent[0])))
            self._recent.popleft()
        self._recent.append(time.monotonic())

    def want(self, ip):
        """the basics for a label: local databases, and the asn / country over dns"""
        if not self._started or not self.eligible(ip):
            return
        if ip not in self.local and ("local", ip) not in self._asked:
            self._asked.add(("local", ip))
            self._lq.put(ip)
        if not self.buildings_fresh:
            self._ask("pdb", "", self._cq)
        self._ask("cymru", ip, self._cq)

    def detail(self, ip):
        """everything, for an info panel: also the registry record and shodan's view. only for the
        one ip being shown (focus), so tabbing past twenty hosts doesn't ask about all of them"""
        self.want(ip)
        self.focus = ip
        if self._started and self.eligible(ip):
            self._ask("rdap", ip, self._dq)
            self._ask("idb", ip, self._dq)

    def _ask(self, svc, ip, q):
        if not self.online or (svc, ip) in self._asked or self.remote.get(ip, {}).get(svc, (0, None))[1] is not None:
            return
        self._asked.add((svc, ip))
        q.put((svc, ip))

    def toggle_online(self):
        self.online = not self.online
        if self.online:
            self._asked = {a for a in self._asked if a[0] == "local"}
        return self.online

    def info(self, ip):
        """everything known about an ip, merged: local beats online for place, online adds the rest"""
        out = dict(self.local.get(ip) or {})
        rem = self.remote.get(ip, {})
        cy = (rem.get("cymru") or (0, None))[1] or {}
        for k in ("asn", "as_name", "prefix", "registry", "allocated"):
            if cy.get(k) and not out.get(k):
                out[k] = cy[k]
        if cy.get("cc") and not out.get("cc"):
            out["cc"] = cy["cc"]
        rd = (rem.get("rdap") or (0, None))[1]
        if rd:
            out.update({k: v for k, v in rd.items() if k != "rcc"})
            if rd.get("rcc") and not out.get("cc"):
                out["cc"] = rd["rcc"]
        idb = (rem.get("idb") or (0, None))[1]
        if idb is not None:
            out["idb"] = idb
        out["pending"] = any((svc, ip) in self._asked and svc not in rem for svc in ("cymru", "rdap", "idb")) or (
            ("local", ip) in self._asked and ip not in self.local
        )
        return out

    def locate(self, ip, name=None):
        """where it is, as far as anything says: {"lat", "lon", "src": "db" | "name", ...} or None"""
        d = self.info(ip) if self.eligible(ip) else {}
        if d.get("city") and d.get("lat") is not None:
            return {"lat": d["lat"], "lon": d["lon"], "src": "db"}
        p = place_of(name)
        if p and p.get("lat") is not None:
            return dict(p, src="name")
        return None

    def brief(self, ip, name=None, rtt=None, home_cc=None, home=None):
        """(short owner, short place) for a label, from whatever's known so far. the place is as
        specific as anything's sure of: a database's city, then the city in its router name, then
        just the country - and none of them if the speed of light rules it out (too_far,
        implausible_cc)"""
        d = self.info(ip) if self.eligible(ip) else {}
        owner = short_owner(d.get("as_name"))
        if d.get("city") and not too_far(d, rtt, home):
            return owner, short_place(d["city"], d.get("state"), d.get("cc"))
        p = place_of(name)
        if p and not too_far(p, rtt, home):
            return owner, p.get("building") or f"near {short_place(p['city'], p['region'])}"
        place = d.get("cc")
        if implausible_cc(place, rtt, home_cc) or (p and place == p.get("cc")):
            place = None
        return owner, place

    def country(self, ip):
        """just the country code (every frame, for every label: so no merging)"""
        cc = (self.local.get(ip) or {}).get("cc")
        if cc:
            return cc
        rem = self.remote.get(ip)
        if not rem:
            return None
        return ((rem.get("cymru") or (0, None))[1] or {}).get("cc") or ((rem.get("rdap") or (0, None))[1] or {}).get(
            "rcc"
        )
