"""
build akasha/places.tsv.gz: the offline gazetteer attribution reads router names against.

    python3 tools/build_places.py            # downloads both sources, writes the table
    python3 tools/build_places.py DIR        # or reads them from DIR (airports.csv, cities15000.txt)

a maintainer's tool: akasha itself never fetches any of this. sources, both free to redistribute:
  - OurAirports (public domain): airports with an IATA code and scheduled service
  - GeoNames cities15000 (CC BY 4.0, https://www.geonames.org): us cities of 15,000 people or more,
    and 50,000 or more elsewhere

rows, tab separated:
  a  iata  city  region  cc  lat  lon            an airport code
  c  key   name  region  cc  lat  lon  pop       a city ("santaclara"): region is the us state, else cc

buildings (carrier hotels) aren't in it: PeeringDB's terms don't allow passing its data on in bulk, so
each akasha fetches that list for itself (akasha/facilities.py).
"""

import csv
import gzip
import io
import os
import re
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "akasha", "places.tsv.gz")
UA = {"User-Agent": "akasha gazetteer build (+https://github.com/MISCHIEF-01/akasha)"}
SOURCES = {
    "airports.csv": "https://davidmegginson.github.io/ourairports-data/airports.csv",
    "cities15000.zip": "https://download.geonames.org/export/dump/cities15000.zip",
}
HEADER = (
    "# akasha gazetteer - built by tools/build_places.py from OurAirports (public domain) and GeoNames\n"
    "# cities15000 (CC BY 4.0, geonames.org). see that script for the format\n"
)


def fetch(src_dir):
    out = {}
    for name, url in SOURCES.items():
        path = os.path.join(src_dir, name) if src_dir else None
        if path and os.path.exists(path):
            with open(path, "rb") as f:
                out[name] = f.read()
            continue
        if src_dir and name == "cities15000.zip" and os.path.exists(os.path.join(src_dir, "cities15000.txt")):
            with open(os.path.join(src_dir, "cities15000.txt"), "rb") as f:
                out["cities15000.txt"] = f.read()
            continue
        print(f"fetching {url}", file=sys.stderr)
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
            out[name] = r.read()
    if "cities15000.zip" in out:
        with zipfile.ZipFile(io.BytesIO(out.pop("cities15000.zip"))) as z:
            out["cities15000.txt"] = z.read("cities15000.txt")
    return out


def key_of(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def region_of(cc, us_state):
    return us_state if cc == "US" and us_state else cc


def airports(raw):
    rows = []
    for a in csv.DictReader(io.StringIO(raw.decode("utf-8"))):
        if a["type"] not in ("large_airport", "medium_airport") or a["scheduled_service"] != "yes":
            continue
        if not re.fullmatch(r"[A-Z]{3}", a["iata_code"] or "") or not a["municipality"]:
            continue
        cc, region = a["iso_country"], a["iso_region"].split("-", 1)[-1]
        city = a["municipality"].split(" (")[0].split(",")[0].strip()
        rows.append(
            ("a", a["iata_code"].lower(), city, region_of(cc, region), cc, a["latitude_deg"], a["longitude_deg"])
        )
    return rows


def cities(raw):
    rows = []
    for line in raw.decode("utf-8").splitlines():
        f = line.split("\t")
        name, ascii_name, lat, lon, cc, admin1, pop = f[1], f[2], f[4], f[5], f[8], f[10], int(f[14] or 0)
        if pop < (15000 if cc == "US" else 50000):
            continue
        region = region_of(cc, admin1 if cc == "US" else None)
        rows.append(("c", key_of(ascii_name), name, region, cc, f"{float(lat):.2f}", f"{float(lon):.2f}", str(pop)))
    return rows


def main():
    src = fetch(sys.argv[1] if len(sys.argv) > 1 else None)
    rows = airports(src["airports.csv"]) + cities(src["cities15000.txt"])
    body = "".join("\t".join(r) + "\n" for r in rows)
    with gzip.open(OUT, "wt", encoding="utf-8", compresslevel=9) as f:
        f.write(HEADER)
        f.write(body)
    kinds = {k: sum(1 for r in rows if r[0] == k) for k in "ac"}
    print(f"wrote {OUT}: {kinds['a']} airports, {kinds['c']} cities, "
          f"{os.path.getsize(OUT) // 1024} KB")  # fmt: skip


if __name__ == "__main__":
    main()
