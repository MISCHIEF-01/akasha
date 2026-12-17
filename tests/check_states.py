"""process states + lifecycle on the fixture tree: zombie, stopped, leak banner, kill prompt, death"""

import os
import signal

from tui import Report, Tui, find_pid, fixture

r = Report("states")
with fixture("procs") as root:
    with Tui(["--no-splash", "--root", str(root), "--depth", "3", "--namedepth", "0", "--leak-window", "12"]) as t:
        t.pump(3)
        t.key("x", 0.2)
        t.key("j", 0.2)
        seen = {"zombie": False, "stopped": False, "hollow": False, "sigma": False}
        for _ in range(15):
            t.pump(0.2)
            txt = t.map_text()
            seen["zombie"] |= "[zombie]" in txt
            seen["stopped"] |= "[stopped]" in txt
            seen["hollow"] |= bool(t.cells("○◌"))
            seen["sigma"] |= "Σ" in txt
        r.check(seen["zombie"], "zombie labelled")
        r.check(seen["stopped"], "stopped process labelled")
        r.check(seen["hollow"], "zombie drawn hollow")
        r.check(seen["sigma"], "parents show rolled-up Σ totals")
        t.key("x", 0.2)
        t.key("j", 0.2)

        t.key("/")
        t.key("fatso\r", 1.0)
        r.check(t.panel_title() == "fatso", "search selects fatso", str(t.panel_title()))
        t.key("k")
        r.check("send TERM to fatso" in t.status(), "k asks before signalling", t.status().strip()[:60])
        t.key("n")
        r.check(find_pid("fatso", root) is not None, "cancel really cancels")

        os.kill(find_pid("fatso", root), signal.SIGKILL)
        seen = set()
        for _ in range(50):
            t.pump(0.05)
            seen |= {c.data for _, _, c in t.cells("✱*ˣ†")}
        r.check("†" in seen and ("✱" in seen or "ˣ" in seen), "death flash / debris / epitaph", "".join(sorted(seen)))

        t.key("esc")
        flagged = False
        for _ in range(25):
            t.pump(1.0)
            if "!!! LEAK !!!" in t.map_text():
                flagged = True
                break
        r.check(flagged, "leak banner appears over the leaker")
        t.key("!")
        t.pump(1.0)
        r.check("!!! LEAK !!!" not in t.map_text(), "! acks it (banner calms to a tag)")
        r.check("[leak]" in t.map_text(), "quiet [leak] tag stays")
r.done()
