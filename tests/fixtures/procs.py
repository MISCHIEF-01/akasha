"""a tree of misbehaving processes: leaker (+8MB/s), burner (100% cpu, 3 motes), zombie_dad
(an unreaped zombie), fatso (300MB rss), stopme (SIGSTOPped). renames itself "fixture"."""

import ctypes
import os
import signal
import time

libc = ctypes.CDLL(None)


def name(n):
    libc.prctl(15, n.encode(), 0, 0, 0)


def child(n, fn):
    pid = os.fork()
    if pid == 0:
        name(n)
        fn()
        os._exit(0)
    return pid


def leaker():
    hoard = []
    while True:
        hoard.append(bytearray(4 << 20))
        time.sleep(0.5)


def busy():
    for i in range(3):
        child(f"mote{i}", lambda: time.sleep(600))
    while True:
        pass


def zombie_dad():
    child("zombie", lambda: None)
    child("nap", lambda: time.sleep(600))
    time.sleep(600)


def fat():
    x = bytearray(300 << 20)
    x[::4096] = b"x" * len(x[::4096])
    time.sleep(600)


name("fixture")
kids = [
    child("leaker", leaker),
    child("burner", busy),
    child("zombie_dad", zombie_dad),
    child("fatso", fat),
    child("stopme", lambda: time.sleep(600)),
]
time.sleep(1)
os.kill(kids[4], signal.SIGSTOP)
signal.signal(signal.SIGCHLD, signal.SIG_IGN)
signal.signal(signal.SIGTERM, lambda *a: [os.killpg(0, 9)])
time.sleep(600)
