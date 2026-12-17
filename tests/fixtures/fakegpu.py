"""
run akasha with a made-up nvidia card instead of libnvidia-ml: deterministic card stats, and gpu
use handed out by process name (the wakes fixture's names), so gpu checks run on any machine.
extra args pass through to akasha.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import akasha.gpu

USE = {"hotorb": (60.0, 2 << 30), "hotmote": (10.0, 256 << 20), "coolorb": (0.0, 64 << 20)}


class FakeCard:
    has, name = True, "RTX TEST"

    def card(self):
        return {
            "util": 37.0,
            "membus": 12.0,
            "vram_used": 3 << 30,
            "vram_total": 16 << 30,
            "temp": 61,
            "power": 120.0,
            "power_limit": 360.0,
        }

    def procs(self):
        out = {}
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    comm = open(f"/proc/{d}/comm").read().strip()
                except OSError:
                    continue
                if comm in USE:
                    out[int(d)] = USE[comm]
        return out


akasha.gpu.GpuMon.open = lambda self: FakeCard()

from akasha.__main__ import main  # noqa: E402

sys.argv = ["akasha"] + sys.argv[1:]
main()
