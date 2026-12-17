"""
every key akasha answers to, in one table. it drives the key handling (input.py calls
InputMixin.key_<action>), the ? screen and the key bar (render.py), and the [keybindings] section of
the config, where any action can be given other keys:

    [keybindings]
    zoom_in = "] +"          # one or more keys, space separated
    track = ["z", "f1"]      # or a list

a key is a single character ("K", "[", "?") or one of the names in NAMES ("tab", "pgup", "space",
"f1"). keys you take for one action are taken off whatever had them by default. q (quit) and esc (let
go of one thing) are fixed, so a config can't lock you out.
"""

import curses

from .config import CONFIG_WARNINGS, USER_KEYS

GROUPS = [
    ("getting around", [
        ("select_next", "tab right", "cycle selection (network view: hosts)"),
        ("select_prev", "shift-tab left", ""),
        ("select_parent", "up", "parent / first child (network view: walk hops)"),
        ("select_child", "down", ""),
        ("dive", "enter", "dive into the selection"),
        ("up_level", "bksp u", "back up a level"),
        ("root", "0 home", "back to the root"),
        ("search", "/", "search by name or pid"),
        ("next_match", "n", "next / previous match"),
        ("prev_match", "N", ""),
        ("let_go", "esc", "let go: log pane, then search, then selection"),
    ]),
    ("camera", [
        ("zoom_out", "[", "zoom out / in (far out: the network view)"),
        ("zoom_in", "]", ""),
        ("pan_up", "w", "pan the map"),
        ("pan_left", "a", ""),
        ("pan_down", "s", ""),
        ("pan_right", "d", ""),
        ("pan_up_far", "W", "pan in big steps"),
        ("pan_left_far", "A", ""),
        ("pan_down_far", "S", ""),
        ("pan_right_far", "D", ""),
        ("center", "h", "recenter"),
        ("track", "z", "lock the camera on the selection"),
    ]),
    ("the rings", [
        ("depth_more", "+ =", "mote depth more / less"),
        ("depth_less", "-", ""),
        ("ring_more", ">", "ring 1 holds more / fewer"),
        ("ring_less", "<", ""),
        ("sort", "f", "cycle the sort field"),
        ("order", "o", "flip the sort order"),
        ("resort", "r", "re-sort now"),
        ("rollup", "t", "Σ subtree totals / self only"),
        ("names", "l", "name depth: all / orbs only / +1 level ..."),
        ("slower", ",", "spin slower / faster"),
        ("faster", ".", ""),
        ("spin", "space", "spin on / off"),
        ("pause", "p", "pause sampling"),
    ]),
    ("what's shown", [
        ("cpu_labels", "c", "cpu / mem / gpu labels"),
        ("mem_labels", "m", ""),
        ("gpu_labels", "G", ""),
        ("colors", "v", "color by branch / heat"),
        ("pss", "P", "memory as rss / pss"),
        ("tracks", "g", "ring tracks"),
        ("tethers", "b", "tethers to the center"),
        ("info", "i", "info panel"),
        ("stats", "x", "system stats"),
        ("logs", "j", "log pane: kernel, the selection's, or network events"),
        ("log_focus", "J", "select the log pane: wide, and w/s W/S scroll it"),
        ("page_up", "pgup", "log pane a page back / forward (while selected)"),
        ("page_down", "pgdn", ""),
        ("help", "?", "this screen"),
    ]),
    ("processes", [
        ("term", "k", "SIGTERM the selection (asks first)"),
        ("signal", "K", "pick a signal to send"),
        ("nicer", "{", "renice: lower / raise priority"),
        ("greedier", "}", ""),
        ("ack", "!", "ack a leak (selected, or all): back if 1.5x worse"),
    ]),
    ("network", [
        ("network", "e", "network: off / quiet / all routes"),
        ("rdns", "E", "host names / raw ips"),
        ("trace", "T", "trace hops to hosts"),
        ("intel", "I", "online lookups (asn over dns, rdap, shodan) on / off"),
        ("sweep", "L", "sweep your subnet for devices (nmap -sn, asks first)"),
        ("portscan", "O", "scan a lan device's top ports (nmap -T2, asks first)"),
    ]),
    ("", [
        ("quit", "q", "bail"),
    ]),
]  # fmt: skip

MOUSE = [
    ("click", "select / click again to dive"),
    ("right-click", "back up a level"),
    ("wheel", "zoom (over the log pane: scroll it)"),
    ("drag", "pan the map"),
]

FIXED = {"quit", "let_go"}
ACTIONS = {a: keys for _, rows in GROUPS for a, keys, _ in rows}

NAMES = {
    "tab": (9,),
    "shift-tab": (curses.KEY_BTAB,),
    "enter": (10, 13, curses.KEY_ENTER),
    "esc": (27,),
    "space": (32,),
    "bksp": (curses.KEY_BACKSPACE, 127, 8),
    "up": (curses.KEY_UP,),
    "down": (curses.KEY_DOWN,),
    "left": (curses.KEY_LEFT,),
    "right": (curses.KEY_RIGHT,),
    "home": (curses.KEY_HOME,),
    "end": (curses.KEY_END,),
    "pgup": (curses.KEY_PPAGE,),
    "pgdn": (curses.KEY_NPAGE,),
    "insert": (curses.KEY_IC,),
    "delete": (curses.KEY_DC,),
    **{f"f{i}": (curses.KEY_F0 + i,) for i in range(1, 13)},
}
SHOWN = {"shift-tab": "⇧tab", "up": "↑", "down": "↓", "left": "←", "right": "→", "enter": "⏎", "bksp": "⌫"}


def codes(key):
    """one key's name or character -> its curses codes, or None if it's neither"""
    if len(key) == 1:
        return (ord(key),)
    return NAMES.get(key.lower())


def shown(key):
    return SHOWN.get(key.lower(), key)


def _split(v):
    """a binding from the config: "a b" or ["a", "b"] -> ["a", "b"] (" " itself is "space")"""
    if isinstance(v, str):
        return ["space"] if v == " " else v.split()
    if isinstance(v, list) and all(isinstance(k, str) for k in v):
        return [("space" if k == " " else k) for k in v]
    return None


def build(user):
    """the defaults with the config's [keybindings] on top -> ({code: action}, {action: [keys]})"""
    keys = {a: k.split() for a, k in ACTIONS.items()}
    fixed = {c: a for a in FIXED for k in keys[a] for c in codes(k)}
    mine = {}
    for name, v in user.items():
        action = name.lower()
        if action not in ACTIONS:
            import difflib

            near = difflib.get_close_matches(action, list(ACTIONS), n=1, cutoff=0.6)
            CONFIG_WARNINGS.append(
                f"keybindings: no action '{name}'" + (f" - did you mean '{near[0]}'?" if near else "")
            )
            continue
        ks = _split(v)
        if action in FIXED:
            if ks != keys[action]:
                CONFIG_WARNINGS.append(f"keybindings: {action} stays on {' '.join(keys[action])}")
            continue
        bad = [k for k in ks or () if codes(k) is None]
        if ks is None or bad:
            CONFIG_WARNINGS.append(
                f"keybindings: '{name}': " + (f"no key called '{bad[0]}'" if bad else 'expected "keys" or a list')
                + " - kept the default"
            )  # fmt: skip
            continue
        for k in [k for k in ks if any(c in fixed for c in codes(k))]:
            CONFIG_WARNINGS.append(f"keybindings: '{k}' always means {fixed[codes(k)[0]].replace('_', ' ')}")
            ks.remove(k)
        mine[action] = ks
    taken = {}
    for action, ks in mine.items():
        for k in ks:
            for c in codes(k):
                if taken.get(c, action) != action:
                    CONFIG_WARNINGS.append(f"keybindings: '{k}' is given to both {taken[c]} and {action}")
                taken.setdefault(c, action)
        keys[action] = ks
    table = {}
    for action, ks in keys.items():
        if action not in mine:
            keys[action] = ks = [k for k in ks if not any(c in taken for c in codes(k))]
        for k in ks:
            for c in codes(k):
                table.setdefault(c, action)
    return table, keys


TABLE, KEYS_OF = build(USER_KEYS)
REBOUND = sorted(a for a in ACTIONS if KEYS_OF[a] != ACTIONS[a].split())


def label(*actions, sep=None):
    """how the key bar and ? name the keys for these actions: each action's first key, run together
    when they're all single characters ("[]"), else with sep between ("tab/⇧tab")"""
    ks = [shown(KEYS_OF[a][0]) for a in actions if KEYS_OF[a]]
    if sep is None:
        sep = "" if all(len(k) == 1 for k in ks) else "/"
    return sep.join(ks)


def help_groups():
    """[(title, [(keys, text)])] for the ? screen: a row's keys are every key of every action on it"""
    out = []
    for title, rows in GROUPS:
        lines = []
        for action, _, text in rows:
            ks = [shown(k) for k in KEYS_OF[action]]
            if text or not lines:
                lines.append([ks, text])
            else:
                lines[-1][0] += ks
        out.append((title, [(" ".join(ks) or "(none)", text) for ks, text in lines]))
    return out


def template():
    """the [keybindings] section --write-config ends with: every action at its keys"""
    import json

    out = ["[keybindings]", "# any action can take other keys; see akasha/keymap.py for the key names"]
    for title, rows in GROUPS:
        out.append(f"# {title}" if title else "#")
        said = ""
        for action, keys, text in rows:
            line = f"{action} = {json.dumps(keys)}"
            out.append(f"{line:<34} # {text or said}" + (" (fixed)" if action in FIXED else ""))
            said = text or said
    return out
