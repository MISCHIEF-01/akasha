"""new processes twinkle + ripple in the creation color, dying ones burst in the destruction color"""

from tui import Report, Tui, fixture

r = Report("births + deaths")
with fixture("spawner") as root:
    with Tui(["--no-splash", "--root", str(root)]) as t:
        t.pump(1.5)
        born, died = set(), set()
        for _ in range(120):
            t.pump(0.05)
            born |= {c.fg for _, _, c in t.cells("✦∘")}
            died |= {c.fg for _, _, c in t.cells("✱ˣ†")}
        r.check("green" in born, "births drawn green", str(born))
        r.check("red" in died, "deaths drawn red", str(died))
r.done()
