"""
carrier hotels: the buildings where networks meet, so a router named after one (910fifteenth) is placed
at its address. the list is PeeringDB's (https://www.peeringdb.com), and akasha doesn't ship it: PeeringDB
asks that its data not be passed on in bulk. each akasha fetches it for itself, once, from PeeringDB's
public api - only while online lookups are on, and only once something needs a label - and keeps the
rows it uses in ~/.cache/akasha/facilities.tsv.gz for FACILITIES_TTL days. akasha --intel reports it and
akasha --forget-intel deletes it.

rows, tab separated, the gazetteer's building rows (see tools/build_places.py):
  f  key  label  city  region  cc  lat  lon      "910fifteenth" -> "910 15th St"
"""

import gzip
import json
import os
import re
import time

URL = "https://www.peeringdb.com/api/fac?depth=0&fields=address1,city,state,country,latitude,longitude"
HEADER = "# akasha's building rows, from PeeringDB facilities (peeringdb.com), fetched by this machine\n"

ONES = "zero first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth \
fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth".split()
TENS = "_ _ twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth".split()
TENS_CARD = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
STREET = {
    "street": "St", "avenue": "Ave", "boulevard": "Blvd", "drive": "Dr", "road": "Rd", "court": "Ct",
    "place": "Pl", "lane": "Ln", "parkway": "Pkwy", "circle": "Cir", "highway": "Hwy", "way": "Way",
    "square": "Sq", "terrace": "Ter", "plaza": "Plz",
}  # fmt: skip
DIRS = {"north": "N", "south": "S", "east": "E", "west": "W", "n": "N", "s": "S", "e": "E", "w": "W"}


def ordinal_word(n):
    """15 -> fifteenth, 42 -> fortysecond"""
    if n < 20:
        return ONES[n]
    t, o = divmod(n, 10)
    return TENS[t] if o == 0 else TENS_CARD[t] + ONES[o]


def key_of(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def address_keys(addr):
    """'910 15th Street' -> ('910 15th St', {'91015th', '910fifteenth'}); None if it isn't a street address"""
    words = re.sub(r"[.,#]", " ", addr).split()
    if len(words) < 2 or not words[0].isdigit():
        return None
    num, rest = words[0], words[1:]
    d = DIRS.get(rest[0].lower()) if len(rest) > 1 else None
    if d:
        rest = rest[1:]
    street = rest[0]
    if not re.fullmatch(r"[A-Za-z]{3,}|\d+(st|nd|rd|th)", street):
        return None
    suffix = STREET.get(rest[1].lower(), rest[1]) if len(rest) > 1 else ""
    label = " ".join(x for x in (num, d, street, suffix) if x)
    keys = {num + key_of(street), num + (d or "").lower() + key_of(street)}
    m = re.fullmatch(r"(\d+)(st|nd|rd|th)", street.lower())
    if m and int(m.group(1)) < 100:
        keys |= {num + ordinal_word(int(m.group(1))), num + (d or "").lower() + ordinal_word(int(m.group(1)))}
    return label, keys


def rows_of(raw):
    """PeeringDB's /api/fac answer -> building rows. raises ValueError if it isn't one"""
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("not a peeringdb facility list")
    rows, seen = [], set()
    for fac in data["data"]:
        got = address_keys(fac.get("address1") or "")
        if not got or fac.get("latitude") is None or fac.get("longitude") is None:
            continue
        label, keys = got
        cc = fac.get("country") or ""
        region = (fac.get("state") or "").upper() if cc == "US" and fac.get("state") else cc
        for k in sorted(keys):
            if k not in seen:
                seen.add(k)
                rows.append(("f", k, label, fac.get("city") or "", region, cc, f"{fac['latitude']:.3f}",
                             f"{fac['longitude']:.3f}"))  # fmt: skip
    return rows


def path():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "akasha", "facilities.tsv.gz")


def save(rows):
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with gzip.open(p + ".tmp", "wt", encoding="utf-8") as f:
        f.write(HEADER)
        f.write("".join("\t".join(r) + "\n" for r in rows))
    os.replace(p + ".tmp", p)


def load():
    """the cached rows as the gazetteer keeps them (key -> (label, city, region, cc, lat, lon)), and
    the file's age in seconds; ({}, None) if there's nothing usable"""
    p, out = path(), {}
    try:
        age = time.time() - os.path.getmtime(p)
        with gzip.open(p, "rt", encoding="utf-8") as f:
            for line in f:
                r = line.rstrip("\n").split("\t")
                if r[0] == "f" and len(r) == 8:
                    out[r[1]] = (r[2], r[3], r[4], r[5], float(r[6]), float(r[7]))
    except (OSError, ValueError, EOFError):
        return {}, None
    return out, age
