"""the network view's log pane: in the same spot as the process pane, what akasha watched happen out there (connections,
routes, latency, the lan) plus the system's word on your links with the chatter dropped. selecting a
host or hop narrows it; the oldest lines fade at its top; hovering widens it to whole lines.
fakenet stands in for the network and the journal, with FAKENET_EVENTS making things happen."""

import os
import re

from tui import FIXTURES, KNOBS, Report, Tui, config

W = KNOBS.LOG_WIDTH
LINES = 10


LINE = re.compile(r"^(\d\d:\d\d:\d\d|[A-Z][a-z]{2} \d\d) |^\(nothing logged\)$")


def pane(t):
    """(width, header row, header, [(row, text)]) of the bottom-left pane"""
    for y in range(t.rows - 2):
        m = re.match(r" (─ [^─]+? ─+)", t.screen.display[y])
        if m and len(m.group(1)) >= W:
            wid = next((i for i in range(len(m.group(1))) if t.cell(1 + i, y).fg == "blue"), len(m.group(1)))
            rows = [(y + i, t.screen.display[y + i][1 : 1 + wid].strip()) for i in range(1, LINES + 1)]
            return wid, y, m.group(1).strip("─ "), [(yy, l) for yy, l in rows if LINE.match(l)]
    return None, None, None, []


def text(p):
    return "\n".join(l for _, l in p[3])


def lum(fg):
    return sum(int(fg[i : i + 2], 16) for i in (0, 2, 4)) if re.fullmatch(r"[0-9a-f]{6}", fg or "") else None


def tab_to(t, want, tries=40):
    for _ in range(tries):
        if want(t.panel_title() or ""):
            return True
        t.key("tab", 0.25)
    return want(t.panel_title() or "")


r = Report("network log")
with Tui(
    ["--no-splash"],
    cols=200,
    rows=55,
    script=os.path.join(FIXTURES, "fakenet.py"),
    env={"FAKENET": "big", "FAKENET_EVENTS": "1", "AKASHA_CONFIG": config(log_lines=LINES)},
) as t:
    t.pump(1.5)
    proc_y0 = pane(t)[1]
    t.wheel(-1, n=5, wait=0.12)
    t.pump(13)
    p = pane(t)
    wid, y0, head, _ = p
    txt = text(p)
    r.check(
        head == "network" and W <= (wid or 0) <= W + 4,
        "a network pane, bottom-left at its resting width",
        f"{head}, {wid} wide",
    )
    r.check(y0 == proc_y0, "in the same rows as the process pane in the process view", f"row {proc_y0} -> {y0}")
    r.check(
        "eth0 connected" in txt and txt.count("got 192.168.1.20 by dhcp") == 1,
        "networkmanager's word, shortened (and a renewed lease said once)",
    )
    r.check("set-hw-addr" not in txt and "supplicant" not in txt, "its wifi-scan chatter dropped")
    r.check("eth0: Link is Up" in txt and "usb 1-2" not in txt, "kernel lines about your links, nothing else")
    r.check("→ 203.0.113.99:8443" in txt and "closed 203.0.113.99:8443" in txt, "a connection opening and closing")
    r.check("→ [2001:db8::5]:443" in txt, "a v6 address keeps its port apart: [addr]:port")
    r.check("203.0.113.98" not in txt, "akasha's own probes aren't news")
    r.check(re.search(r"traced \d+ routes", txt) is not None, "the burst of traces on opening, folded into one line")
    y = next((yy for yy, l in p[3] if "latency 4 → 80ms" in l), None)
    r.check(y is not None and t.cell(13, y).bold, "a latency spike, as a warning (bold)")

    link = next((l for _, l in p[3] if "Link is Up" in l), "")
    r.check(link.endswith("…"), "a long line is cut at rest", link[-20:])
    t.hover(10, y0 + LINES, wait=0.6)
    q = pane(t)
    r.check(
        q[0] is not None and q[0] > wid and "flow control rx/tx" in text(q),
        "hovering widens it to whole lines",
        f"{wid} -> {q[0]} wide",
    )
    t.hover(t.cols - 10, 10, wait=0.6)
    r.check(pane(t)[0] == wid, "pointer away: back to its width at rest", f"{pane(t)[0]} wide")
    t.click(10, y0 + LINES)
    t.hover(t.cols - 10, 10, wait=0.6)
    r.check(
        pane(t)[2] == "network" and t.panel_title() is None, "a click on it doesn't reach the map", str(t.panel_title())
    )
    r.check(
        (pane(t)[0] or 0) > wid and "J/esc done" in t.keybar(),
        "it selects the pane instead: wide, with its keys",
        f"{pane(t)[0]} wide",
    )
    t.key("esc", 0.6)
    r.check(pane(t)[0] == wid, "esc lets go of it", f"{pane(t)[0]} wide")

    t.key("L", 0.4)
    t.key("y", 3.0)
    t.pump(1.5)
    t.hover(10, pane(t)[1] + LINES, wait=0.6)
    txt = text(pane(t))
    t.hover(t.cols - 10, 10, wait=0.6)
    r.check("new device: Foxconn .77" in txt, "a device the sweep found")
    r.check("MSI .41 is GAMING-PC" in txt, "a name it turned out to have")
    r.check(
        re.search(r"sweep of 192\.168\.1\.0/24: \d+ devices up, 2 new, 2 unconfirmed", txt) is not None,
        "and the sweep's tally",
    )
    r.check(tab_to(t, lambda s: s == "living-room-tv.local"), "tab reaches a lan device")
    t.key("O", 0.3)
    t.key("y", 2.5)
    t.hover(10, pane(t)[1] + LINES, wait=0.6)
    p = pane(t)
    r.check(
        p[2] == "living-room-tv.local" and "22/tcp ssh, 80/tcp http, 8080/tcp http-proxy" in text(p),
        "selected, its pane: the scan's open ports",
        f"{p[2]}: {text(p)[-60:]}",
    )
    r.check("eth0" not in text(p) and "203.0.113" not in text(p), "and nothing about anyone else")
    t.hover(t.cols - 10, 10, wait=0.6)

    r.check(tab_to(t, lambda s: s == "203.0.113.23"), "tab reaches the host whose latency jumped")
    t.pump(0.5)
    p = pane(t)
    r.check(
        p[2] == "203.0.113.23" and "route to 203.0.113.23" in text(p) and "latency 4 → 80ms" in text(p),
        "selected host: its route and its latency",
        f"{p[2]}: {text(p)[:80]}",
    )
    r.check("203.0.113.99" not in text(p) and "eth0" not in text(p), "and nothing else")
    t.key("up", 0.6)
    p = pane(t)
    r.check(
        (p[2] or "").startswith("hop ") and len(re.findall(r"route to ", text(p))) >= 2,
        "a hop: the routes through it",
        f"{p[2]}: {len(re.findall('route to ', text(p)))} routes",
    )

    t.key("esc", 0.3)
    t.key("esc", 0.8)
    p = pane(t)
    rows = p[3]
    r.check(len(rows) == LINES, "a full pane", f"{len(rows)} lines")
    fgs = [t.cell(4, yy).fg for yy, _ in rows]
    ls = [lum(f) for f in fgs[:3]]
    r.check(None not in ls and ls[0] < ls[1] < ls[2], "its oldest three lines fade, the topmost faintest", str(fgs[:4]))
    r.check(all(lum(f) is None for f in fgs[3:]), "the rest at full strength", str(fgs[3:]))

    def back():
        m = re.search(r"· (\d+) newer$", pane(t)[2] or "")
        return int(m.group(1)) if m else 0

    def shown():
        return [l[:30] for _, l in pane(t)[3]]

    newest = shown()
    t.key("J", 0.6)
    p = pane(t)
    r.check(
        (p[0] or 0) > wid and t.cell(1, p[1]).fg == "white",
        "J selects it: wide, its header brightened",
        f"{p[0]} wide, {t.cell(1, p[1]).fg}",
    )
    t.key("W", 0.4)
    t.key("W", 0.4)
    t.key("W", 0.4)
    most = back()
    t.key("S", 0.4)
    t.key("S", 0.4)
    t.key("S", 0.4)
    r.check(
        most >= 3 and back() == 0 and shown() == newest,
        "W pages back to its oldest, S to its newest",
        f"{most} lines of history",
    )
    t.key("w", 0.4)
    r.check(back() == 1 and shown()[1:] == newest[:-1], "w: one line back, the header counts what's below", pane(t)[2])
    t.wheel(+1, x=10, y=pane(t)[1] + 5, wait=0.4)
    r.check(back() == min(4, most), "the wheel over it scrolls three more", pane(t)[2])
    t.wheel(-1, x=10, y=pane(t)[1] + 5, wait=0.4)
    r.check(back() == max(0, min(4, most) - 3) and "network" in pane(t)[2], "and back, without zooming", pane(t)[2])
    t.hover(t.cols - 10, 10, wait=0.3)
    t.key("s", 0.4)
    t.key("s", 0.4)
    r.check(back() == 0, "s: back to the newest")
    t.key("w", 0.4)
    held = shown()
    t.pump(2.5)
    r.check(shown() == held, "scrolled back, it holds still")
    t.key("esc", 0.6)
    t.key("w", 0.6)
    r.check(
        back() == 1 and (pane(t)[0] or 0) <= wid + 4,
        "esc lets go (back to its width at rest); w pans again",
        f"{pane(t)[2]}, {pane(t)[0]} wide (at rest {wid})",
    )
    t.key("tab", 0.6)
    r.check(back() == 0, "something else selected: back to its newest", str(pane(t)[2]))
r.done()
