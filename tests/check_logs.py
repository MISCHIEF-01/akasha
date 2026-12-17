"""the log pane: kernel tail by default (dim / bold warning / red error), j hides it, and selecting a
process swaps in its own journal lines plus kernel lines that name it - its subtree's with Σ on.
uses fakelog's stand-in journal, so it runs anywhere."""

import os
import re

from tui import FIXTURES, KNOBS, Report, Tui, fixture

LINES, WIDTH = KNOBS.LOG_LINES, KNOBS.LOG_WIDTH


LINE = re.compile(r"^(\d\d:\d\d:\d\d|[A-Z][a-z]{2} \d\d) |^\(nothing logged\)$")


def pane(t, x0=1, width=WIDTH):
    """(header row, header text, [line texts]) of the log pane (bottom-left by default)"""
    for y in range(t.rows - 2):
        s = t.screen.display[y][x0 : x0 + width]
        if s.startswith("─ ") and s.endswith("─"):
            lines = [
                t.screen.display[y + i][x0 : x0 + width].strip() for i in range(1, min(LINES, t.rows - 2 - y - 1) + 1)
            ]
            return y, s.strip("─ "), [l for l in lines if LINE.match(l)]
    return None, None, []


def row_of(t, text):
    return next((y for y in range(t.rows) if text in t.screen.display[y]), None)


r = Report("log pane")
with (
    fixture("wakes") as root,
    Tui(["--no-splash", "--root", str(root)], script=os.path.join(FIXTURES, "fakelog.py")) as t,
):
    t.pump(3)
    y0, head, lines = pane(t)
    r.check(head == "kernel" and any("usb 1-2: reset" in l for l in lines), "kernel tail shows by default", str(head))
    y = row_of(t, "nvme0: I/O 12")
    x = t.screen.display[y].index("nvme0") if y is not None else 0
    r.check(y is not None and t.cell(x, y).fg == "red", "an error line is red", str(y is not None and t.cell(x, y).fg))
    y = row_of(t, "thermal: CPU0")
    x = t.screen.display[y].index("thermal") if y is not None else 0
    r.check(y is not None and t.cell(x, y).bold and t.cell(x, y).fg != "red", "a warning is bold")
    y = row_of(t, "usb 1-2: reset")
    x = t.screen.display[y].index("usb") if y is not None else 0
    r.check(y is not None and not t.cell(x, y).bold and t.cell(x, y).fg != "red", "an ordinary line is plain")

    usb = next((l for l in lines if "usb 1-2: reset" in l), "")
    r.check(usb.endswith("…") and len(usb) <= WIDTH, "at rest it's narrow, long lines cut", usb[-24:])
    t.hover(10, y0 + LINES, wait=0.6)
    r.check("using xhci_hcd" in t.text(y0, y0 + LINES + 1), "hovering it shows whole lines")
    t.hover(t.cols - 10, 3, wait=0.6)
    r.check("using xhci_hcd" not in t.text(y0, y0 + LINES + 1), "and pointer away, it's narrow again")

    t.key("j", 0.6)
    r.check(pane(t)[1] is None and "usb 1-2: reset" not in t.text(), "j hides it")
    t.key("j", 0.6)
    r.check(pane(t)[1] == "kernel", "j brings it back")

    t.key("/", 0.3)
    t.key("hotorb\r", 1.0)
    t.pump(1.5)
    y1, head, lines = pane(t)
    txt = "\n".join(lines)
    r.check(
        head is not None and head.startswith("hotorb [") and head.endswith("Σ"),
        "selecting a process: its pane",
        str(head),
    )
    r.check("rendering frame 2" in txt, "with its own journal lines")
    r.check("kernel: hotmote[" in txt and "segfault" in txt, "and kernel lines naming its subtree (Σ)")
    r.check("usb 1-2" not in txt and "nvme0" not in txt, "and nothing unrelated")
    r.check(y1 == y0, "the pane stays put when the selection changes", f"row {y0} -> {y1}")
    t.click(10, y1 + LINES)
    r.check(
        (t.panel_title() or "").startswith("hotorb"),
        "a click on the pane doesn't reach the map",
        str(t.panel_title()),
    )
    t.key("esc", 0.6)
    r.check(
        (t.panel_title() or "").startswith("hotorb"),
        "(it selected the pane: esc lets go of that first)",
        str(t.panel_title()),
    )

    t.key("t", 1.5)
    _, head, lines = pane(t)
    txt = "\n".join(lines)
    r.check(
        head is not None and not head.endswith("Σ") and "rendering frame 2" in txt and "segfault" not in txt,
        "Σ off: its own lines only, not its mote's",
        str(head),
    )
    t.key("t", 0.5)

    t.key("/", 0.3)
    t.key("coolorb\r", 1.0)
    t.pump(1.0)
    _, head, lines = pane(t)
    r.check(
        head is not None and head.startswith("coolorb") and lines == ["(nothing logged)"],
        "a quiet process says so",
        f"{head}: {lines}",
    )
    t.key("esc", 0.3)
    t.key("esc", 0.8)
    r.check(pane(t)[1] == "kernel", "deselecting: back to the kernel tail")
    t.key("?", 0.5)
    r.check("log pane" in t.text(), "help mentions j")

with (
    fixture("wakes") as root,
    Tui(["--no-splash", "--root", str(root)], rows=24, script=os.path.join(FIXTURES, "fakelog.py")) as t,
):
    t.pump(2)
    t.key("/", 0.3)
    t.key("hotorb\r", 1.0)
    t.pump(1.0)
    box = max((y for y in range(t.rows) if t.screen.display[y].startswith("╰")), default=None)
    y1, head, lines = pane(t)
    r.check(
        box is not None and y1 is not None and y1 > box,
        "on a short terminal it sits below the info panel",
        f"panel ends row {box}, pane header row {y1}",
    )
r.done()
