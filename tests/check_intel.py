"""attribution: who's behind remote hosts and hops. a country code on each host's label (from a local
.mmdb, or team cymru's asn-over-dns), and in the info panel the asn, owner, place, registry record and
shodan's view. registry / shodan lookups only for what you've settled on (not everything tab passes),
never for a private address, not at all with I off, and cached on disk across runs. hops with nothing
better are placed by the city in their router name, or a ceiling from their latency. carrier hotels
come from peeringdb's building list, fetched once (while online lookups are on) and cached, never shipped.
fakenet's FAKEINTEL stand-ins answer every lookup, so nothing here reaches the internet."""

import json
import os
import re
import subprocess
import sys
import tempfile

from tui import FIXTURES, REPO, Report, Tui, config

tmp = tempfile.mkdtemp()
log = os.path.join(tmp, "lookups.log")
dump = os.path.join(tmp, "layout.json")
ENV = {"FAKENET": "big", "FAKEINTEL": "1", "FAKEINTEL_LOG": log, "XDG_CACHE_HOME": tmp, "AKASHA_DEBUG_LAYOUT": dump}


def calls(kind=None):
    try:
        with open(log) as f:
            rows = [line.split() for line in f if line.strip()]
    except OSError:
        return []
    return [ip for k, ip in rows if kind in (None, k)]


def tab_to(t, title, tries=40):
    for _ in range(tries):
        if (t.panel_title() or "") == title:
            return True
        t.key("tab", 0.25)
    return (t.panel_title() or "") == title


def panel(t):
    return t.text(0, 16)


r = Report("attribution")
with Tui(["--no-splash"], cols=240, rows=55, script=os.path.join(FIXTURES, "fakenet.py"), env=ENV) as t:
    t.pump(1.5)
    t.wheel(-1, n=5, wait=0.12)
    t.key("j", 0.2)
    t.pump(4)
    m = t.map_text()
    r.check(
        re.search(r"203\.0\.113\.20 \S+ 45ms Example Net · Amsterdam NL", m) is not None,
        "a host's label: its owner (short) and where it is (local db)",
    )
    r.check(
        re.search(r"198\.51\.100\.30 \S+ 26ms Example Net · JP", m) is not None,
        "...or just the country its asn says (cymru over dns)",
    )
    with open(dump) as f:
        labels = json.load(f)["labels"]
    for ip, want, why in (
        ("10.62.0.1", "ae-2 4.4ms · 910 15th St", "a carrier hotel: its address, short (and home's place)"),
        ("10.70.0.1", "be-7 4.9ms", "a name the speed of light rules out (Santa Clara, 4.9ms from Denver): no place"),
    ):
        r.check(labels.get(ip) == want, why, str(labels.get(ip)))
    r.check(calls("pdb") == ["-"], "peeringdb's building list is fetched, once", str(calls("pdb")))
    fac = os.path.join(tmp, "akasha", "facilities.tsv.gz")
    r.check(os.path.exists(fac), "...and kept in the cache")
    private = [ip for ip in calls() if ip.startswith(("10.", "100.64.", "192.168."))]
    r.check(not private, "nothing private is ever looked up", str(private[:4]))
    r.check(not calls("rdap") and not calls("idb"), "registry and shodan wait until you select something")

    r.check(tab_to(t, "203.0.113.20"), "tab reaches the host")
    t.pump(3)
    p = panel(t)
    for want, why in (
        ("AS64500 Example Net", "its network (the readable half of its name)"),
        ("owner Example Hosting B.V.", "who the registry says owns it"),
        ("in Amsterdam, North Holland, NL", "where it is"),
        ("net 203.0.113.0/24  EXAMPLE-NET  ripe  2010", "its netblock"),
        ("abuse abuse@example.net", "who to tell"),
        ("shodan: ports 22 443 · tags cdn", "what shodan has seen"),
        ("1 known cve: CVE-2023-0001", "and known cves"),
    ):
        r.check(want in p, f"panel: {why}", want)
    only = calls("rdap") == ["203.0.113.20"] and calls("idb") == ["203.0.113.20"]
    r.check(only, "only the host you settled on was asked about, not the ones tab passed", f"rdap {calls('rdap')}")

    t.key("up", 0.8)
    p = panel(t)
    r.check("within ~2000 km (by its 20.0ms)" in p, "a nameless hop: how far it can be, by its latency")
    r.check("private address: nothing to look up" in p, "and it says why there's nothing else")
    t.key("up", 0.8)
    p = panel(t)
    said = "its name says Santa Clara CA, but that's" in p
    r.check(said and re.search(r"~1,\d{3} km away and it answers in 4\.9ms", p), "...and its panel says why")

    t.key("I", 0.4)
    r.check("online lookups off" in t.status(), "I turns online lookups off", t.status().strip()[:60])
    r.check(re.search(r"this session \d+ asn, 1 rdap, 1 shodan, 1 peeringdb · cache", t.status()) is not None,
            "...and says what this session has asked", t.status().strip()[20:110])  # fmt: skip
    before = len(calls("rdap"))
    t.key("esc", 0.3)
    r.check(tab_to(t, "198.51.100.30"), "tab to another host")
    t.pump(2.5)
    r.check(len(calls("rdap")) == before, "with them off, selecting asks nobody", f"{len(calls('rdap')) - before} new")
    r.check("AS64501" in panel(t), "what's already known still shows")
    t.key("I", 0.4)
    t.pump(2.5)
    r.check("198.51.100.30" in calls("rdap"), "back on, it asks")
    t.key("?", 0.5)
    r.check("online lookups" in t.text(), "help lists I")
    t.quit()

r.check(os.path.exists(os.path.join(tmp, "akasha", "intel.json")), "answers are cached on disk")
open(log, "w").close()
with Tui(["--no-splash"], cols=200, rows=55, script=os.path.join(FIXTURES, "fakenet.py"), env=ENV) as t:
    t.pump(1.5)
    t.wheel(-1, n=5, wait=0.12)
    t.key("j", 0.2)
    t.pump(4)
    r.check("203.0.113.20" not in calls(), "...so the next run doesn't ask again", str(calls()[:4]))
    r.check("Amsterdam NL" in t.map_text(), "and still knows")
    r.check(not calls("pdb"), "the building list isn't fetched again while it's young", str(calls("pdb")))
    with open(dump) as f:
        got = json.load(f)["labels"].get("10.62.0.1")
    r.check(got == "ae-2 4.4ms · 910 15th St", "...and buildings still read from it", str(got))

env = dict(os.environ, XDG_CACHE_HOME=tmp, AKASHA_CONFIG="/nonexistent", PYTHONPATH=REPO)
out = subprocess.run([sys.executable, "-m", "akasha", "--intel"], env=env, capture_output=True, text=True).stdout
r.check(re.search(r"intel\.json: \S+, \d+ addresses", out) is not None and "registry (rdap)" in out,
        "akasha --intel reports the cache", out.splitlines()[0] if out else "")  # fmt: skip
r.check(re.search(r"facilities\.tsv\.gz: \S+, \d+ building names from peeringdb, fetched 0 days ago", out)
        is not None, "...and the building list", out)  # fmt: skip
subprocess.run([sys.executable, "-m", "akasha", "--forget-intel"], env=env, capture_output=True)
gone = not os.path.exists(os.path.join(tmp, "akasha", "intel.json")) and not os.path.exists(fac)
r.check(gone, "akasha --forget-intel deletes both")

off, cache = config(intel_online=False), tempfile.mkdtemp()
open(log, "w").close()
with Tui(["--no-splash"], cols=200, rows=55, script=os.path.join(FIXTURES, "fakenet.py"),
         env=dict(ENV, AKASHA_CONFIG=off, XDG_CACHE_HOME=cache)) as t:  # fmt: skip
    t.pump(1.5)
    t.wheel(-1, n=5, wait=0.12)
    t.pump(4)
    r.check(not calls(), "online lookups off: nothing is asked, peeringdb included", str(calls()[:4]))
    r.check(not os.path.exists(os.path.join(cache, "akasha", "facilities.tsv.gz")), "...and nothing fetched")

cfg = os.path.join(tmp, "config.toml")
with open(cfg, "w") as f:
    f.write("intel_max_per_min = 4\n")
open(log, "w").close()
with Tui(["--no-splash"], cols=240, rows=55, script=os.path.join(FIXTURES, "fakenet.py"),
         env=dict(ENV, AKASHA_CONFIG=cfg, XDG_CACHE_HOME=tempfile.mkdtemp())) as t:  # fmt: skip
    t.pump(1.5)
    t.wheel(-1, n=5, wait=0.12)
    t.pump(6)
    r.check(len(calls()) == 4, "INTEL_MAX_PER_MIN is a hard ceiling", f"{len(calls())} lookups in ~6s")
    t.key("I", 0.4)
    r.check(
        "waited for the ceiling" in t.status(), "and the summary says it held some back", t.status().strip()[20:110]
    )
r.done()
