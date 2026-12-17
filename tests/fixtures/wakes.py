"""wakes: an orb and a mote that both burn cpu, plus a cool mote and a cool orb.
renames itself "wakes"."""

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


def spin():
    while True:
        pass


def hotorb():
    child("hotmote", spin)
    child("coolmote", lambda: time.sleep(600))
    spin()


name("wakes")
child("hotorb", hotorb)
child("coolorb", lambda: time.sleep(600))
signal.signal(signal.SIGTERM, lambda *a: [os.killpg(0, 9)])
time.sleep(600)
