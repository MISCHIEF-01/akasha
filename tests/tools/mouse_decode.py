"""prints what curses decodes each mouse event as, to a log file. run it in your real terminal,
click / scroll / drag around, it exits after 1.5s of nothing. this is how we found out horizontal
scroll arrives as BUTTON3_PRESSED and wheel releases as REPORT_MOUSE_POSITION."""

import curses
import sys


def main(scr):
    scr.keypad(True)
    curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
    curses.mouseinterval(0)
    sys.stdout.write("\033[?1002h")
    sys.stdout.flush()
    names = {v: k for k, v in vars(curses).items() if k.startswith(("BUTTON", "REPORT")) and isinstance(v, int)}
    out = open(sys.argv[1] if len(sys.argv) > 1 else "/tmp/akasha-mdecode.log", "w")
    scr.timeout(1500)
    while True:
        ch = scr.getch()
        if ch == -1:
            break
        if ch == curses.KEY_MOUSE:
            try:
                _, x, y, _, b = curses.getmouse()
                bits = [n for v, n in sorted(names.items()) if v and b & v == v and bin(v).count("1") == 1]
                out.write(f"{x},{y} {hex(b)} {bits}\n")
            except curses.error as e:
                out.write(f"err {e}\n")
        else:
            out.write(f"key {ch}\n")
        out.flush()


curses.wrapper(main)
