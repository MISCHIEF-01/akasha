"""
drive akasha in a real pty and read the screen back through pyte (a terminal emulator in python).

    with Tui(["--no-splash"]) as t:
        t.pump(2)              # let it draw
        t.key("e")             # keys go in raw, like a terminal would send them
        t.wheel(-1)            # mouse goes in as SGR escape codes, same as xterm/ghostty
        print(t.text())        # the screen as plain text
        t.cell(x, y).fg        # or per-cell color/bold, for checking the color scheme
"""

import contextlib
import fcntl
import gzip
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time

import pyte

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(REPO, "tests", "fixtures")

os.environ.setdefault("AKASHA_CONFIG", "/nonexistent")
sys.path.insert(0, REPO)
from akasha import config as KNOBS  # noqa: E402, F401

CACHE = os.path.join(tempfile.mkdtemp(prefix="akasha-test-cache-"), "")
os.makedirs(os.path.join(CACHE, "akasha"))
with gzip.open(os.path.join(CACHE, "akasha", "facilities.tsv.gz"), "wt") as _f:
    _f.write("# empty, for tests\n")


def config(**knobs):
    """a config file setting these knobs (the rest stay at the defaults), for Tui(env={"AKASHA_CONFIG": ...}):
    a check that depends on a starting state says so here instead of on what ships"""
    import json
    import tempfile

    path = os.path.join(tempfile.mkdtemp(), "config.toml")
    with open(path, "w") as f:
        f.write("".join(f"{k} = {json.dumps(v)}\n" for k, v in knobs.items()))
    return path


class Screen(pyte.Screen):
    """pyte, plus the two scroll commands it lacks (SU / SD, CSI n S / CSI n T). ncurses uses them to
    move a block of lines inside a scroll region - a log pane gaining a line, say - and without them
    those rows would read back blank"""

    def _scroll(self, n, up):
        top, bottom = (self.margins.top, self.margins.bottom) if self.margins else (0, self.lines - 1)
        y, x = self.cursor.y, self.cursor.x
        self.cursor.y = top
        (self.delete_lines if up else self.insert_lines)(n or 1)
        self.cursor.y, self.cursor.x = y, x

    def scroll_up(self, n=1, *_, **__):
        self._scroll(n, True)

    def scroll_down(self, n=1, *_, **__):
        self._scroll(n, False)


class Stream(pyte.ByteStream):
    csi = dict(pyte.ByteStream.csi, S="scroll_up", T="scroll_down")


KEYS = {
    "up": "\x1bOA",
    "down": "\x1bOB",
    "right": "\x1bOC",
    "left": "\x1bOD",
    "tab": "\t",
    "btab": "\x1b[Z",
    "enter": "\r",
    "esc": "\x1b",
    "bksp": "\x7f",
}


class Tui:
    def __init__(self, argv=(), cols=160, rows=48, script=None, env=None):
        self.cols, self.rows = cols, rows
        cmd = [sys.executable, script] if script else [sys.executable, "-m", "akasha"]
        cmd += list(argv)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ.update(
                TERM="xterm-256color",
                LANG="C.UTF-8",
                LC_ALL="C.UTF-8",
                PYTHONPATH=REPO,
                AKASHA_CONFIG=os.environ.get("AKASHA_CONFIG", "/nonexistent"),
                XDG_CACHE_HOME=CACHE,
            )
            os.environ.update(env or {})
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.chdir(REPO)
            os.execvp(cmd[0], cmd)
        self.screen = Screen(cols, rows)
        self.stream = Stream(self.screen)
        self.exit_status = None

    def pump(self, secs):
        """feed whatever akasha draws for this long into the emulator"""
        end = time.time() + secs
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.02)
            if r:
                try:
                    self.stream.feed(os.read(self.fd, 65536))
                except OSError:
                    return

    def key(self, k, wait=0.3):
        os.write(self.fd, KEYS.get(k, k).encode())
        self.pump(wait)

    def _sgr(self, b, x, y, release=False):
        os.write(self.fd, f"\x1b[<{b};{x + 1};{y + 1}{'m' if release else 'M'}".encode())

    def wheel(self, d, n=1, x=None, y=None, wait=0.15):
        """d=+1 zooms in (wheel up), -1 zooms out"""
        x = self.cols // 2 if x is None else x
        y = self.rows // 2 if y is None else y
        for _ in range(n):
            self._sgr(64 if d > 0 else 65, x, y)
            self.pump(wait)

    def click(self, x, y, button=0, wait=0.3):
        self._sgr(button, x, y)
        self._sgr(button, x, y, release=True)
        self.pump(wait)

    def hover(self, x, y, wait=0.4):
        """the pointer moves here with no button down (xterm 1003 motion)"""
        self._sgr(35, x, y)
        self.pump(wait)

    def drag(self, x0, y0, x1, y1, wait=0.3):
        self._sgr(0, x0, y0)
        self._sgr(32, x1, y1)
        self._sgr(0, x1, y1, release=True)
        self.pump(wait)

    def lines(self):
        return self.screen.display

    def text(self, top=0, bottom=None):
        return "\n".join(l.rstrip() for l in self.screen.display[top:bottom])

    def map_text(self):
        """everything above the status + key rows"""
        return self.text(0, self.rows - 2)

    def status(self):
        return self.screen.display[self.rows - 2]

    def keybar(self):
        return self.screen.display[self.rows - 1]

    def cell(self, x, y):
        return self.screen.buffer[y][x]

    def cells(self, chars, top=0, bottom=None):
        """[(x, y, cell)] for every cell showing one of chars"""
        bottom = self.rows - 2 if bottom is None else bottom
        out = []
        for y in range(top, bottom):
            row = self.screen.buffer[y]
            for x in range(self.cols):
                c = row[x]
                if c.data in chars:
                    out.append((x, y, c))
        return out

    def divider(self):
        """the column of the line down the left panels' edge (PANELS = "left"), or None"""
        rows = self.rows - 2
        count = {x: sum(self.cell(x, y).data in "│┤" for y in range(rows)) for x in range(self.cols // 2)}
        best = max(count, key=lambda x: (count[x], x), default=None)
        return best if best is not None and count[best] > rows // 2 else None

    def panel_title(self):
        """title of the info box in the top-left, or None"""
        t = self.screen.display[0]
        return t.split("─ ", 1)[1].split(" ─", 1)[0].strip() if t.startswith("╭─ ") else None

    def quit(self):
        if self.exit_status is not None:
            return self.exit_status
        try:
            os.write(self.fd, b"q")
        except OSError:
            pass
        self.pump(0.5)
        for _ in range(20):
            done, st = os.waitpid(self.pid, os.WNOHANG)
            if done:
                self.exit_status = st
                return st
            time.sleep(0.1)
        os.kill(self.pid, signal.SIGKILL)
        self.exit_status = os.waitpid(self.pid, 0)[1]
        return self.exit_status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.quit()


@contextlib.contextmanager
def fixture(name, *args):
    """start tests/fixtures/<name>.py in its own process group; yields its pid, kills the group after"""
    p = subprocess.Popen([sys.executable, os.path.join(FIXTURES, name + ".py"), *args], start_new_session=True)
    try:
        time.sleep(1.5)
        yield p.pid
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()


def find_pid(comm, under=None):
    """pid of a process by its short name (optionally only inside one process group)"""
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            if open(f"/proc/{d}/comm").read().strip() != comm:
                continue
            if under is not None and os.getpgid(int(d)) != under:
                continue
            return int(d)
        except OSError:
            pass
    return None


class Report:
    def __init__(self, name):
        self.name, self.fails = name, 0
        print(f"== {name}")

    def check(self, ok, what, detail=""):
        print(f"  {'ok  ' if ok else 'FAIL'} {what}" + (f"  ({detail})" if detail else ""))
        self.fails += 0 if ok else 1
        return ok

    def note(self, what):
        print(f"       {what}")

    def done(self):
        print(f"  -> {'passed' if not self.fails else f'{self.fails} failed'}")
        sys.exit(1 if self.fails else 0)
