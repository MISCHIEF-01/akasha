"""
run akasha with a stand-in journal: a fixed kernel log (one line naming the wakes fixture's hotmote
by pid) and journal lines for hotorb, so the log pane can be checked on any machine.
extra args pass through to akasha.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import akasha.logs


def pid_of(comm):
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                if open(f"/proc/{d}/comm").read().strip() == comm:
                    return int(d)
            except OSError:
                pass
    return None


def follow_kernel(self):
    now = time.time()
    mote = pid_of("hotmote")
    for i, (prio, msg) in enumerate(
        [
            (6, "usb 1-2: reset high-speed USB device number 4 using xhci_hcd"),
            (3, "nvme0: I/O 12 QID 3 timeout, aborting"),
            (4, "thermal: CPU0 package temperature above threshold, cpu clock throttled"),
            (6, f"hotmote[{mote}]: segfault at 0 ip 0000000000401000 sp 00007ffd error 4"),
            (6, "ata2: SATA link down (SStatus 0 SControl 300)"),
        ]
    ):
        yield now - 60 + i, prio, msg, None, None, "kernel"
    while True:
        time.sleep(3600)


def query_procs(self, pids):
    out = []
    for pid in pids:
        try:
            comm = open(f"/proc/{pid}/comm").read().strip()
        except OSError:
            continue
        if comm == "hotorb":
            out += [
                (time.time() - 30, 6, "rendering frame 1", pid, comm, "journal"),
                (time.time() - 20, 6, "rendering frame 2", pid, comm, "journal"),
            ]
    return out


akasha.logs.LogMon.follow_kernel = follow_kernel
akasha.logs.LogMon.query_procs = query_procs
akasha.logs.shutil.which = lambda name: "/fake/" + name

from akasha.__main__ import main  # noqa: E402

sys.argv = ["akasha"] + sys.argv[1:]
main()
