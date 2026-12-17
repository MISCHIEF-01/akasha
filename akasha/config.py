"""
every knob akasha has, plus the loader that lets ~/.config/akasha/config.toml override them.

this is the default configuration.
"""

import json
import os
import re

KNOBS = r"""
# >>> KNOBS
# [starting_state]
SHOW_RINGS = false    # the dotted ring tracks (g)
SHOW_TETHERS = false  # lines from the center to ring 1 (b; --no-tethers at launch)
SHOW_CPU = true       # cpu% in the labels (c)
SHOW_MEM = false      # memory in the labels (m)
SHOW_GPU = false      # gpu% in the labels, for processes using the card (G)
NAME_DEPTH = 1        # label this many levels deep: 0 = every level, 1 = orbs only (l; --namedepth)
SHOW_INFO = true      # the info panel for whatever's selected (i)
SHOW_HUD = true       # the system stats (x)
LOGS = true           # the log pane: kernel messages or a selected process's; network events in the network view (j)
SORT = "cpu"          # what decides who gets a slot: cpu mem gpu pid name kids (f cycles)
SORT_DESC = true      # biggest first (o flips)
ROLLUP = true         # Σ: labels, sort and heat count a whole subtree; false = each process alone (t)
COLOR_MODE = "heat" # local bodies by "branch" (BODY_COLORS alternating) or "heat" (by cpu, see HEAT) (v)
PSS = false           # memory as pss (shared pages split fairly) instead of rss (P; --pss)
SPIN = true           # the rings turning (space)
SPEED = 1.0           # ring speed multiplier, 0.125 to 8 (, and . halve / double it)
NET_ON = true        # the network overlay (e cycles off / quiet / all routes; --net at launch)
BEAMS_FULL = false    # ...starting on all routes rather than quiet (arrows + lightning, routes only for the selection)
RDNS = true           # host names by reverse dns, rather than raw ips (E; --no-rdns)
TRACE = true          # traceroute hosts in the network view to draw the hops (T; --no-trace)

# [screen]
PANELS = "left"       # the stats, info panel and log pane: "left" (one column, the map to its right) or "corners"

# [rings]
RADIUS = 9            # radius of ring 1 around the center (rows)
DEPTH = 5             # levels to draw (1 = no motes)
LAYERMAX = 16         # max orbs on ring 1 before "+N more"
CHILDMAX = 6          # max motes per body
MOTE_FRAC = 0.42      # an orb's system radius = RADIUS * this (more when depth > 2)
SYSTEM_MARGIN = 0.6   # rows of clearance between neighbouring mote systems
SPACEMOD = 2.3        # x stretch to compensate for tall terminal cells
MAX_LANES = 4         # ring 1 splits into up to this many concentric lanes when crowded
RING_GROW = 1.3       # ring 1 may only stretch to this x its base radius before it adds a lane
LEAF_ARC = 2.5        # arc (rows) a moteless orb wants
LABEL_ARC = 1.5       # extra arc per orb so neighbouring labels get breathing room
LANE_SLACK = 1.15     # need this much headroom before dropping a lane (stops flip-flopping)
KEEP_SLACK = 1.5      # a shown body keeps its slot until it drops below rank limit * this
DISC_MIN = 4.0        # smallest the center disc may shrink to (rows)
DISC_CLEAR = 1.5      # gap kept between the disc and the innermost mote ring

# [motion]
INTERVAL = 1.5        # seconds between /proc samples
FRAME_MS = 40         # redraw tick in ms, ~25fps (--fps overrides)
IDLE_FRAME_MS = 100   # when nothing's spinning (paused / spin off), drop to 10fps
RING_SPIN = 1.5       # deg/sec for ring 1 around the center (~4 min per lap)
MOTE_SPEED = 4.0      # deg/sec for motes around their parent
SPIN_REF = 10.0       # every this-much cpu% adds 1x mote speed
SPIN_MAX = 6.0        # cap on the extra mote multiplier (so 7x max)
RING_LOAD_GAIN = 2.0  # ring 1 spins up to (1 + this)x when the focused tree saturates every core
EASE_TAU = 0.45       # seconds for bodies to glide to a new slot (bigger = lazier)

# [bodies]
SIZE_TIERS = [[16777216, "·"], [134217728, "•"], [1073741824, "●"], ["inf", "⬤"]]  # [bytes up to, glyph]: size = memory
PULSE_MAP = {"·" = "•", "•" = "●", "●" = "◉", "⬤" = "⬤"}  # hot bodies swell to this glyph on the beat
HOT_CPU = 15.0        # cpu% at which a body starts pulsing
WAKE_MIN = 2.0        # a process's own cpu% before it grows a wake
WAKE_PER = 3.0        # cpu% per wake segment
WAKE_MAX = 16         # longest wake, in segments

# [log_pane]
LOG_LINES = 20        # how many lines it shows
LOG_WIDTH = 48        # its width at rest, in columns (never more than half the screen); hovering widens it to fit
LOG_FADE = 3          # the oldest lines at its top fade out, this many rows
LOG_HISTORY = 400     # how far back it scrolls (J, then w/s or the wheel)
LOG_REFRESH = 3.0     # seconds between re-reading a selected process's journal

# [graphics]
GPU = true            # read the nvidia card (libnvidia-ml, ships with the driver): system stats, per-process gpu%
GPU_RAY_MIN = 5.0     # a process's own gpu% before it sends out rays (more rays as it climbs: 25%, 50%)
GPU_RAY_BRIGHT = 75.0 # ...and at this gpu% they stop being faint

# [colors]
STRUCT_COLOR = "blue"        # structure: ring tracks, tethers, routes, the center disc
PACKET_COLOR = "yellow"      # transmissions: the lightning on routes
BIRTH_COLOR = "green"        # creation: newborn twinkle + ripple
DEATH_COLOR = "red"          # destruction: death flash, debris, epitaph
BODY_COLORS = ["magenta", "white"]  # local bodies (processes); branches alternate through these
HOST_COLOR = "cyan"          # network bodies: remote hosts
LOCALHOST_COLOR = "magenta"  # localhost - your own stuff, so it wears the local color
HEAT = [[1.0, "blue"], [5.0, "cyan"], [15.0, "green"], [40.0, "yellow"], ["inf", "red"]]  # heat mode (v): [cpu%, color]

# [camera]
PAN_STEP = [8, 4]     # wasd pan step in [cols, rows]; shift = 3x
PAN_TAU = 0.12        # camera glide time for keyboard panning (drag is instant)
FOLLOW_ON_SELECT = true  # selecting something locks the camera onto it (z toggles)
FOLLOW_TAU = 0.22     # how tightly the camera chases a tracked object (lower = snappier)

# [lifecycle]
BIRTH_SECS = 1.2      # how long the birth ripple lasts
DEATH_SECS = 1.4      # how long the death debris lasts
DEBRIS = 7            # particles per death
TICKER_SECS = 6.0     # how long a birth/death stays in the status-bar ticker
TICKER_MAX = 4        # most ticker events shown at once
HIST_LEN = 40         # samples kept for sparklines (40 x 1.5s = 1 min)

# [leaks]
LEAK_WINDOW = 180.0   # seconds of history to judge a leak on (--leak-window overrides)
LEAK_MIN_MB = 32.0    # must have grown at least this many MB...
LEAK_MIN_FRAC = 0.10  # ...and at least this fraction of where it started
LEAK_MONO = 0.75      # ...and grown on at least this fraction of samples (steady, not spiky)
LEAK_LOUD = 60.0      # seconds the pulsing banner stays up before calming to a [leak] tag
LEAK_PLATEAU = 0.25   # flag clears once growth over the window drops under this x LEAK_MIN_MB
LEAK_ESCALATE = 1.5   # banner comes back when memory hits this multiple of where it last alarmed
LEAK_COOLDOWN = 120.0 # ...but never sooner than this many quiet seconds after it calmed / was acked

# [network]
RDNS_THREADS = 4
HOST_MAX = 24         # most remote hosts drawn in the process view; the rest fold into "+N hosts"
HOST_TIERS = [[1024, "✧"], [102400, "✦"], [1048576, "✶"], ["inf", "✷"]]  # [bytes/sec up to, glyph]
BOLT_GROW = 0.12      # seconds for a lightning bolt to run the length of its route
BOLT_FADE = 0.45      # seconds for it to fade out afterwards
BOLT_MIN_PERIOD = 0.7 # busiest links strike about this often (seconds)...
BOLT_MAX_PERIOD = 4.0 # ...trickles this rarely

# [network_view]
NETVIEW_AT = 4        # zoom the process view out to this radius and the network view takes over
NETVIEW_HOSTS = 48    # host cap in the network view
NET_ENTER_ZOOM = 2.0  # the network view opens this zoomed in
NET_EXIT_ZOOM = 8.0   # zoom in past this and you're back in the process view
NET_ZOOM_MIN = 0.4
NET_ZOOM_STEP = 1.25  # per wheel notch / [ ]
LATENCY_RINGS = [1, 10, 100, 1000]  # ms rings drawn in the network view
ROUTE_CHASE = 8.0     # cells a second the selected route's lights run outward from home (0: lit, but still)
HOP_GAP = 2.0         # rows between hops on a route when there's room (zoomed out they squeeze; hosts stay put)
TRACE_TARGETS = 16    # trace at most this many hosts (busiest first)
TRACE_TTL = 300.0     # re-trace a host after this many seconds
TRACE_MAX_HOPS = 20
TRACE_TIMEOUT = 25.0
TRACE_THREADS = 2
TRACE_QUIET_STOP = 4  # stop a trace after this many silent hops in a row

# [local_network]
LAN = true            # show the devices on your local network in the network view (from the kernel's neighbour table)
LAN_PING = true       # ping them for a latency: one echo each, every LAN_PING_EVERY seconds, network view only
LAN_PING_EVERY = 10.0
LAN_KEEP = 1800.0     # seconds a device stays after it was last seen (in the table, answering ping or its name):
                      # phones and gadgets sleep through pings, so this is long
LAN_NAMES = true      # ask each device its name over multicast dns (one query each, every LAN_NAME_EVERY seconds)
LAN_NAME_EVERY = 600.0
LAN_NO_RTT_MS = 1.0   # where a device that won't answer ping sits
LAN_SCAN_PORTS = 50   # O scans this many of the most common ports (nmap -T2, asks first)

# [attribution]
INTEL = true          # who's behind remote hosts and hops: asn, owner, country / city, in labels and info panels
INTEL_ONLINE = true   # also ask online (I toggles): team cymru's asn over dns, the registry's rdap, shodan internetdb
INTEL_TTL = 7.0       # days to keep online answers (cached in ~/.cache/akasha/intel.json; akasha --intel shows it)
INTEL_MAX_PER_MIN = 60  # hard ceiling on online lookups a minute, all services together (more waits its turn)
FACILITIES_TTL = 30.0  # days before peeringdb's building list is fetched again (~/.cache/akasha/facilities.tsv.gz)
GEO_DIRS = ["/usr/share/GeoIP", "/var/lib/GeoIP", "~/.local/share/akasha"]  # where to find .mmdb geo / asn databases
# <<< KNOBS
"""


# ---------------------------------------------------------------------------------------------
# the KNOBS string above is toml (so --write-config can copy it verbatim). everything below turns it
# into python values, then applies the user's file on top.
# ---------------------------------------------------------------------------------------------
_KNOB_RE = re.compile(r"^([A-Z][A-Z0-9_]*)\s*=\s*(.+?)\s*(?:#\s*(.*))?$")


def _knob_lines():
    """[(section, NAME, raw_value, comment)] straight from this file's KNOBS block"""
    out, section, inside = [], None, False
    if True:
        for s in KNOBS.splitlines():
            if s.startswith("# >>> KNOBS"):
                inside = True
                continue
            if s.startswith("# <<< KNOBS"):
                break
            if not inside or not s.strip():
                continue
            m = re.match(r"^# \[(\w+)\]$", s)
            if m:
                section = m.group(1)
                continue
            m = _KNOB_RE.match(s)
            if m:
                # a '#' inside a string value would confuse the split; none of ours have one
                out.append((section, m.group(1), m.group(2), m.group(3) or ""))
    return out


def _toml_loads(text):
    try:
        import tomllib
    except ImportError:  # python < 3.11
        return None
    return tomllib.loads(text)


def _parse_value(raw):
    """one knob value: tomllib when available, else json (our values only use the shared subset:
    numbers, "strings", true/false, [lists] and {"inline" = "tables"})"""
    got = _toml_loads(f"v = {raw}")
    if got is not None:
        return got["v"]
    return json.loads(raw.replace(" = ", ": "))


def _inf(v):
    return float("inf") if v == "inf" else v


# python-side shapes for the knobs whose toml spelling differs
_TUPLES = {"PAN_STEP", "LATENCY_RINGS"}
_TIERS = {"SIZE_TIERS", "HEAT", "HOST_TIERS"}


def _to_python(name, v):
    if name in _TIERS:
        return [(_inf(a), b) for a, b in v]
    if name in _TUPLES:
        return tuple(v)
    return v


DEFAULTS = {}
SECTIONS = {}
for _sec, _name, _raw, _comment in _knob_lines():
    DEFAULTS[_name] = _to_python(_name, _parse_value(_raw))
    SECTIONS.setdefault(_sec, []).append((_name, _raw, _comment))
globals().update(DEFAULTS)

# ---- internal constants (not knobs) ----
NODECHAR = "●"  # placeholder; the real glyph comes from SIZE_TIERS
SPARK = "▁▂▃▄▅▆▇█"
SORTS = ["cpu", "mem", "gpu", "pid", "name", "kids"]
SIGNALS = [("t", "TERM", 15), ("k", "KILL", 9), ("i", "INT", 2), ("h", "HUP", 1), ("s", "STOP", 19), ("c", "CONT", 18)]
NCPU = os.cpu_count() or 1


# ---------------------------------------------------------------------------------------------
# user config
# ---------------------------------------------------------------------------------------------
def config_path():
    if os.environ.get("AKASHA_CONFIG"):
        return os.path.expanduser(os.environ["AKASHA_CONFIG"])
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "akasha", "config.toml")


CONFIG_PATH = config_path()
CONFIG_WARNINGS = []  # problems with the user's file; shown at startup + by --check-config
CONFIG_APPLIED = []  # knobs the user's file changed
USER_KEYS = {}  # the file's [keybindings] table, as written (keymap.py makes sense of it)


# knobs that only take some values
CHOICES = {"SORT": SORTS, "COLOR_MODE": ["branch", "heat"], "PANELS": ["left", "corners"]}
RANGES = {"NAME_DEPTH": (0, 6), "SPEED": (0.125, 8.0), "DEPTH": (1, 6)}


def _coerce(name, default, v):
    """make the user's value the same shape as the default, or raise ValueError"""
    v = _shape(name, default, v)
    if name in CHOICES and v not in CHOICES[name]:
        raise ValueError("expected one of " + " ".join(CHOICES[name]))
    if name in RANGES and not RANGES[name][0] <= v <= RANGES[name][1]:
        raise ValueError(f"expected {RANGES[name][0]} to {RANGES[name][1]}")
    return v


def _shape(name, default, v):
    if name in _TIERS:
        if not isinstance(v, list) or not all(isinstance(t, list) and len(t) == 2 for t in v):
            raise ValueError("expected a list of [limit, value] pairs")
        out = []
        for a, b in v:
            a = _inf(a)
            if not isinstance(a, (int, float)) or not isinstance(b, str):
                raise ValueError('expected [number or "inf", "text"] pairs')
            out.append((a, b))
        return out
    if isinstance(default, bool):
        if not isinstance(v, bool):
            raise ValueError("expected true or false")
        return v
    if isinstance(default, int):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v):
            raise ValueError("expected a whole number")
        return int(v)
    if isinstance(default, float):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("expected a number")
        return float(v)
    if isinstance(default, str):
        if not isinstance(v, str):
            raise ValueError("expected text in quotes")
        return v
    if isinstance(default, tuple):
        if not isinstance(v, list) or len(v) != len(default) and name == "PAN_STEP":
            raise ValueError(f"expected a list like {list(default)}")
        return tuple(v)
    if isinstance(default, list):
        if not isinstance(v, list):
            raise ValueError("expected a list")
        return v
    if isinstance(default, dict):
        if not isinstance(v, dict):
            raise ValueError('expected an inline table like {"a" = "b"}')
        return v
    return v


def _flatten(d, out):
    for k, v in d.items():
        if isinstance(v, dict) and k.upper() not in DEFAULTS:
            _flatten(v, out)  # a [section] table - sections are just for organizing
        else:
            out[k] = v
    return out


# friendlier names people reach for (the ones from the color scheme's own vocabulary)
ALIASES = {
    "structure_color": "STRUCT_COLOR",
    "transmission_color": "PACKET_COLOR",
    "creation_color": "BIRTH_COLOR",
    "destruction_color": "DEATH_COLOR",
    "local_colors": "BODY_COLORS",
    "network_color": "HOST_COLOR",
    "remote_color": "HOST_COLOR",
}


def load_user_config():
    if not os.path.exists(CONFIG_PATH):
        return
    try:
        import tomllib
    except ImportError:
        CONFIG_WARNINGS.append("config file ignored: needs python 3.11+ (tomllib)")
        return
    try:
        with open(CONFIG_PATH, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        CONFIG_WARNINGS.append(f"couldn't read {CONFIG_PATH}: {e}")
        return
    import difflib

    for k in [k for k in data if k.lower() == "keybindings"]:
        if isinstance(data[k], dict):
            USER_KEYS.update(data.pop(k))
    names = {k.lower(): k for k in DEFAULTS}
    for key, v in _flatten(data, {}).items():
        name = names.get(key.lower()) or ALIASES.get(key.lower())
        if name is None:
            near = difflib.get_close_matches(key.lower(), list(names) + list(ALIASES), n=1, cutoff=0.6)
            CONFIG_WARNINGS.append(f"unknown setting '{key}'" + (f" - did you mean '{near[0]}'?" if near else ""))
            continue
        try:
            globals()[name] = _coerce(name, DEFAULTS[name], v)
            CONFIG_APPLIED.append(name)
        except ValueError as e:
            CONFIG_WARNINGS.append(f"'{key}': {e} - kept the default")


load_user_config()


def template():
    """a fully commented config file with every knob at its default"""
    out = [
        "# akasha config. every setting is listed at its default; delete what you don't change.",
        "# sections are only for organizing - any key can live anywhere. key names aren't case sensitive.",
        f"# location: {CONFIG_PATH}  (or set AKASHA_CONFIG / pass --config)",
        "# colors: green yellow blue magenta cyan white red (your terminal theme picks the actual shades)",
        "",
    ]
    for sec, knobs in SECTIONS.items():
        out.append(f"[{sec}]")
        for name, raw, comment in knobs:
            line = f"{name.lower()} = {raw}"
            out.append(f"{line:<34} # {comment}" if comment else line)
        out.append("")
    from .keymap import template as keys_template  # (here: keymap reads this module's USER_KEYS)

    return "\n".join(out + keys_template())
