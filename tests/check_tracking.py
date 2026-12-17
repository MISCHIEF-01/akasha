"""selecting locks the camera on: a fast mote stays put on screen while the system swings around it"""

import re

from tui import Report, Tui, fixture

r = Report("tracking")
with fixture("procs") as root:
    with Tui(["--no-splash", "--root", str(root), "--depth", "3"], cols=150, rows=46) as t:
        t.pump(2.5)
        t.key(".", 0.1)
        t.key(".", 0.1)
        t.key(".", 0.1)
        t.key("/")
        t.key("mote0\r", 2.0)

        def where():
            for y, l in enumerate(t.lines()[: t.rows - 2]):
                m = re.search(r"mote0 \d", l)
                if m:
                    return m.start(), y

        spots = []
        for _ in range(6):
            spots.append(where())
            t.pump(0.5)
        xs = [s[0] for s in spots if s]
        ys = [s[1] for s in spots if s]
        r.check(len(xs) >= 5, "mote0 visible the whole time (one frame may be under an orb's label)", str(spots))
        if xs:
            r.check(
                max(xs) - min(xs) <= 3 and max(ys) - min(ys) <= 1,
                "camera holds it still",
                f"x {min(xs)}..{max(xs)} y {min(ys)}..{max(ys)}",
            )
        r.check("tracking mote0" in t.status(), "status says tracking")
        t.wheel(+1)
        t.wheel(-1)
        r.check("tracking mote0" in t.status(), "mouse wheel doesn't break the lock")
        t.key("d", 1.0)
        r.check("tracking" not in t.status(), "panning releases it")
r.done()
