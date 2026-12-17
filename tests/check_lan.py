"""lan devices in the network view: hollow triangles in one slice by the trunk, on their ping latency,
and the two nmap jobs (port scan, subnet sweep) that only ever run after a y - and never at a remote host.
uses fakenet's stand-ins for the arp table, ping and nmap, so nothing touches the real network."""

import json
import math
import os
import re
import tempfile

from tui import FIXTURES, Report, Tui

tmp = tempfile.mkdtemp()
dump, nmlog = os.path.join(tmp, "layout.json"), os.path.join(tmp, "nmap.log")
open(nmlog, "w").close()


def nmap_calls():
    with open(nmlog) as f:
        return [line.split() for line in f if line.strip()]


def tab_to(t, want, tries=40):
    for _ in range(tries):
        if want(t.panel_title() or ""):
            return True
        t.key("tab", 0.25)
    return want(t.panel_title() or "")


r = Report("lan devices")
with Tui(
    ["--no-splash"],
    cols=200,
    rows=55,
    script=os.path.join(FIXTURES, "fakenet.py"),
    env={"FAKENET": "big", "AKASHA_DEBUG_LAYOUT": dump, "FAKENET_NMAP_LOG": nmlog},
) as t:
    t.pump(2)
    t.key("j", 0.2)
    t.wheel(-1, n=5, wait=0.12)
    t.pump(4)
    idle, talking = t.cells("△"), t.cells("▲")
    r.check(len(idle) >= 4, "idle lan devices drawn as hollow triangles", f"{len(idle)} △")
    r.check(len(talking) >= 1, "a device you're connected to is a filled one", f"{len(talking)} ▲")
    r.check(
        {c.fg for _, _, c in idle + talking} == {"cyan"},
        "in the network-body color",
        str({c.fg for _, _, c in idle + talking}),
    )
    gw = len(re.findall(r"192\.168\.1\.1(?!\d)", t.map_text()))
    r.check(gw == 1, "the router stays a hop on the trunk, not a second device", f"{gw} on screen")

    with open(dump) as f:
        doc = json.load(f)
    S, R1 = doc["hosts"], doc["rings"]["1"]
    lan = {k for k in S if k.startswith("192.168.1.")}
    r.check(
        abs(math.hypot(*S["192.168.1.50"]) - R1) <= 1.0,
        "one that ignores ping waits on the 1ms band",
        f"r {math.hypot(*S['192.168.1.50']):.1f} vs ring {R1:.1f}",
    )
    around = [k in lan for k, _ in sorted(S.items(), key=lambda kv: math.atan2(kv[1][1], kv[1][0]))]
    runs = sum(1 for i in range(len(around)) if around[i] and not around[i - 1])
    r.check(runs == 1, "lan devices sit together in one slice", f"{runs} run(s) of {len(lan)} devices")

    m = t.map_text()
    for want, why in (
        ("living-room-tv.local", "a device that names itself over mdns"),
        ("Quectel .36", "a connected device, by maker"),
        ("AzureWave .50", "an idle one, by maker"),
        ("private .42", "a randomized mac reads as private"),
        ("MSI .41", "aliased maker names"),
    ):
        r.check(want in m, f"{why}: {want}")
    r.check(tab_to(t, lambda s: s == "living-room-tv.local"), "tab reaches a lan device", str(t.panel_title()))
    r.check("lan device" in t.text(0, 12) and "scan its top 50" in t.text(0, 12), "its panel offers a scan")
    r.check(
        "mdns:    living-room-tv.local" in t.text(0, 14) and "maker:   Samsung" in t.text(0, 14),
        "and says where its names came from",
    )
    t.key("O", 0.4)
    r.check("scan living-room-tv.local (192.168.1.40)'s top 50" in t.status(), "O asks first", t.status().strip()[:70])
    r.check(
        t.cell(2, t.rows - 2).fg != "red", "and the question isn't dressed as an alarm", str(t.cell(2, t.rows - 2).fg)
    )
    t.key("x", 0.6)
    r.check(not nmap_calls(), "any other key cancels, and nothing was sent", f"{len(nmap_calls())} nmap runs")
    t.key("O", 0.3)
    t.key("y", 1.5)
    calls = nmap_calls()
    r.check(
        len(calls) == 1
        and "-T2" in calls[0]
        and calls[0][-1] == "192.168.1.40"
        and calls[0][calls[0].index("--top-ports") + 1] == "50",
        "y runs one polite top-50 scan",
        " ".join(calls[0]) if calls else "no runs",
    )
    panel = t.text(0, 16)
    r.check("22/tcp" in panel and "ssh" in panel and "8080/tcp" in panel, "open ports land in its panel")

    r.check(tab_to(t, lambda s: s.startswith("203.")), "tab reaches a remote host", str(t.panel_title()))
    t.key("O", 0.4)
    r.check(
        "only scans your lan" in t.text() and not t.status().startswith(" ?"),
        "O refuses a remote host outright",
        t.status().strip()[:70],
    )
    r.check(len(nmap_calls()) == 1, "...without running anything", f"{len(nmap_calls())} nmap runs")

    t.key("esc", 0.3)
    t.key("L", 0.4)
    r.check("sweep 192.168.1.0/24" in t.status(), "L asks before sweeping", t.status().strip()[:70])
    t.key("y", 3.0)
    calls = nmap_calls()
    r.check(
        len(calls) == 2 and "-sn" in calls[1] and calls[1][-1] == "192.168.1.0/24",
        "y sweeps your subnet",
        " ".join(calls[-1]),
    )
    r.check("Foxconn .77" in t.map_text(), "a device only the sweep found appears")
    r.check(
        "GAMING-PC" in t.map_text() and "MSI .41" not in t.map_text(), "the sweep's netbios query names a windows box"
    )
    m = t.map_text()
    r.check("192.168.1.99" not in m and ".98" not in m, "phantoms from the sweep never show up as devices")
    r.check("Samsung .88" in m, "a quiet phone the sweep found does")
    t.pump(23)
    r.check("Samsung .88" in t.map_text(), "...and stays, though nothing's heard from it since")
    r.check(tab_to(t, lambda s: s == "Samsung .88"), "tab reaches it")
    r.check(
        re.search(r"last seen \d+s ago \(kept 30m\)", t.text(0, 14)) is not None,
        "its panel says how long it's been quiet",
    )
    t.key("esc", 0.3)
    t.key("?", 0.5)
    r.check("sweep your subnet" in t.text() and "top ports" in t.text(), "help lists L and O")
r.done()
