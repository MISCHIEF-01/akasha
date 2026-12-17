"""config file: template round-trips, user values apply, typos get a suggestion"""

import os
import subprocess
import sys
import tempfile

from tui import REPO, Report

r = Report("config")


def akasha(*args, cfg):
    env = dict(os.environ, PYTHONPATH=REPO, AKASHA_CONFIG=cfg)
    return subprocess.run([sys.executable, "-m", "akasha", *args], capture_output=True, text=True, env=env, cwd=REPO)


with tempfile.TemporaryDirectory() as d:
    cfg = os.path.join(d, "config.toml")
    p = akasha("--write-config", cfg, cfg=cfg)
    r.check(p.returncode == 0 and os.path.exists(cfg), "--write-config writes a file", p.stdout.strip())
    p = akasha("--write-config", cfg, cfg=cfg)
    r.check(p.returncode != 0, "...and refuses to overwrite it")
    p = akasha("--check-config", cfg=cfg)
    r.check(
        p.returncode == 0 and "0 settings changed" in p.stdout,
        "template round-trips at all defaults",
        p.stdout.strip().splitlines()[-1],
    )
    open(cfg, "w").write(
        '[colors]\nstructure_color = "magenta"\n\n[motion]\nring_spin = 3\nmote_sped = 2\nfps = "x"\n'
        '[rings]\ndepth = "deep"\n'
    )
    p = akasha("--check-config", cfg=cfg)
    out = p.stdout
    r.check("struct_color" in out and "'magenta'" in out, "alias structure_color -> STRUCT_COLOR applied")
    r.check("ring_spin" in out and "3.0" in out, "int given for a float knob is accepted")
    r.check("did you mean 'mote_speed'" in out, "typo gets a suggestion")
    r.check("'depth': expected a whole number" in out, "wrong type is rejected, default kept")
    r.check(p.returncode == 1, "--check-config exits 1 when something's wrong")
    for line in out.strip().splitlines():
        r.note(line)
r.done()
