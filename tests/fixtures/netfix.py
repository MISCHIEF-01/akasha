"""real sockets: a localhost server/client pair (~400KB/s), a throttled https download from
pypi.org, and an idle connection to github.com. needs outbound network for the last two."""

import ctypes
import os
import signal
import socket
import ssl
import time

libc = ctypes.CDLL(None)


def name(n):
    libc.prctl(15, n.encode(), 0, 0, 0)


def child(n, fn):
    pid = os.fork()
    if pid == 0:
        name(n)
        try:
            fn()
        finally:
            os._exit(0)
    return pid


PORT = 47123


def server():
    ls = socket.socket()
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind(("127.0.0.1", PORT))
    ls.listen(4)
    c, _ = ls.accept()
    chunk = b"x" * 20000
    while True:
        c.sendall(chunk)
        time.sleep(0.05)


def client():
    time.sleep(0.5)
    s = socket.create_connection(("127.0.0.1", PORT))
    while s.recv(65536):
        pass


def fetcher():
    ctx = ssl.create_default_context()
    while True:
        s = ctx.wrap_socket(socket.create_connection(("pypi.org", 443)), server_hostname="pypi.org")
        s.sendall(b"GET /simple/ HTTP/1.1\r\nHost: pypi.org\r\nAccept-Encoding: identity\r\n\r\n")
        t = time.time()
        while time.time() - t < 60:
            if not s.recv(16384):
                break
            time.sleep(0.05)


def idler():
    _conn = socket.create_connection(("github.com", 443))
    time.sleep(600)


name("netfix")
for n, f in (("server", server), ("client", client), ("fetcher", fetcher), ("idler", idler)):
    child(n, f)
signal.signal(signal.SIGTERM, lambda *a: os.killpg(0, 9))
time.sleep(600)
