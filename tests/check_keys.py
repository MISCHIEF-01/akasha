"""keys come from one table (akasha/keymap.py): the config's [keybindings] moves them, the ? screen and
the key bar show whatever they're bound to, and a key the config takes for one action stops doing
what it did by default. q and esc can't be moved. the ? screen fits above the status bar."""

import os
import re
import subprocess
import sys
import tempfile

from tui import REPO, Report, Tui

r = Report("keys")
tmp = tempfile.mkdtemp()
cfg = os.path.join(tmp, "config.toml")
with open(cfg, "w") as f:
    f.write('[keybindings]\ntrack = "y"\ntethers = ["x", "f2"]\nzoom_inn = "]"\nquit = "Q"\npan_up = "q w"\n')

env = dict(os.environ, PYTHONPATH=REPO, AKASHA_CONFIG=cfg)
out = subprocess.run([sys.executable, "-m", "akasha", "--check-config"], env=env, capture_output=True, text=True).stdout
r.check(re.search(r"key track +'z' -> 'y'", out) is not None, "--check-config lists a rebound key")
r.check(re.search(r"key stats +'x' -> '\(none\)'", out) is not None, "...and what lost its key to it")
r.check("did you mean 'zoom_in'" in out, "a misspelled action gets a suggestion")
r.check("quit stays on q" in out and "'q' always means quit" in out, "q can't be moved or taken")

with Tui(["--no-splash"], env={"AKASHA_CONFIG": cfg}) as t:
    t.pump(1.0)
    r.check(" y track" in t.keybar(), "the key bar shows the new key", t.keybar().strip()[:90])
    t.key("y", 0.3)
    r.check("select something to track" in t.status(), "the new key does it")
    t.key("x", 0.3)
    r.check("tethers o" in t.status(), "a key taken from another action does the new one", t.status().strip()[-40:])
    t.key("?", 0.5)
    text = t.text()
    r.check(re.search(r"\by +lock the camera", text) is not None, "? shows the new key")
    r.check(re.search(r"\(none\) +system stats", text) is not None, "...and what's left without one")
    t.key("?", 0.3)
    r.check(t.quit() is not None, "q still quits")

with Tui(["--no-splash"], cols=160, rows=48, env={"AKASHA_CONFIG": "/nonexistent"}) as t:
    t.pump(1.0)
    t.key("?", 0.5)
    rows = t.text().splitlines()
    top = next((i for i, line in enumerate(rows) if "controls" in line), None)
    bottom = max((i for i, line in enumerate(rows) if "╯" in line), default=None)
    r.check(top is not None and bottom is not None and bottom < t.rows - 2, "? fits above the status bar",
            f"rows {top}-{bottom} of {t.rows}")  # fmt: skip
    for want in ("getting around", "camera", "processes", "network", "what you're seeing", "tab → ⇧tab ←"):
        r.check(want in t.text(), f"? has {want!r}")

start = os.path.join(tmp, "start.toml")
with open(start, "w") as f:
    f.write('[starting_state]\nsort = "mem"\nsort_desc = false\nrollup = false\nname_depth = 1\n'
            'color_mode = "heat"\nspin = false\nspeed = 2.0\n')  # fmt: skip
with Tui(["--no-splash"], env={"AKASHA_CONFIG": start}) as t:
    t.pump(1.0)
    st = t.status()
    for want, why in (("sort mem↑ self", "sort, order and Σ"), ("names≤1", "name depth"), ("heat", "color mode"),
                      ("⊘spin", "spin"), ("×2", "speed")):  # fmt: skip
        r.check(want in st, f"starts with the config's {why}", st.strip()[:100])
r.done()
