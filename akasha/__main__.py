"""
akasha - a radial process + network monitor for the terminal.

    akasha                      run it
    akasha --write-config       drop a commented config at ~/.config/akasha/config.toml
    akasha --check-config       show what your config changes (and anything wrong with it)
    akasha --config FILE        use another config file
"""

import os
import sys


def _early_env(argv):
    if "--config" in argv:
        i = argv.index("--config")
        if i + 1 < len(argv):
            os.environ["AKASHA_CONFIG"] = argv[i + 1]
    os.environ.setdefault("ESCDELAY", "25")


_early_env(sys.argv)

import argparse  # noqa: E402
import curses  # noqa: E402
import locale  # noqa: E402

from . import config  # noqa: E402
from .app import run  # noqa: E402


def write_config(path):
    path = os.path.expanduser(path)
    if os.path.exists(path):
        print(f"{path} already exists - not overwriting it. (move it aside, or pass a different path)")
        return 1
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(config.template() + "\n")
    print(f"wrote {path}")
    return 0


def check_config():
    print(
        f"config: {config.CONFIG_PATH}"
        + ("" if os.path.exists(config.CONFIG_PATH) else "  (doesn't exist - all defaults)")
    )
    changed = [n for n in config.CONFIG_APPLIED if getattr(config, n) != config.DEFAULTS[n]]
    for name in changed:
        print(f"  {name.lower():<20} {config.DEFAULTS[name]!r} -> {getattr(config, name)!r}")
    if os.path.exists(config.CONFIG_PATH):
        same = len(config.CONFIG_APPLIED) - len(changed)
        print(
            f"  {len(changed)} setting{'s' if len(changed) != 1 else ''} changed"
            + (f", {same} listed at their default" if same else "")
        )
    from . import keymap

    for action in keymap.REBOUND:
        print(f"  key {action:<16} {keymap.ACTIONS[action]!r} -> {' '.join(keymap.KEYS_OF[action]) or '(none)'!r}")
    for w in config.CONFIG_WARNINGS:
        print(f"  !! {w}")
    return 1 if config.CONFIG_WARNINGS else 0


def main():
    C = config
    ap = argparse.ArgumentParser(prog="akasha", description="radial process + network monitor")
    ap.add_argument("--root", type=int, default=1, help="pid to treat as root (default 1)")
    ap.add_argument("--depth", type=int, default=C.DEPTH)
    ap.add_argument("--radius", type=int, default=C.RADIUS)
    ap.add_argument("--interval", type=float, default=C.INTERVAL, help="sample interval, seconds")
    ap.add_argument("--no-splash", action="store_true")
    ap.add_argument(
        "--leak-window",
        type=float,
        default=C.LEAK_WINDOW,
        help="seconds of steady growth before something gets flagged as leaking",
    )
    ap.add_argument("--pss", action="store_true", help="start with pss memory instead of rss")
    ap.add_argument("--fps", type=float, default=0, help="redraw rate (default 25)")
    ap.add_argument("--no-tethers", action="store_true", help="start without the center-to-ring-1 lines")
    ap.add_argument("--net", action="store_true", help="start with the network overlay on")
    ap.add_argument("--no-rdns", action="store_true", help="never reverse-dns remote hosts")
    ap.add_argument("--no-trace", action="store_true", help="never traceroute hosts")
    ap.add_argument(
        "--namedepth",
        type=int,
        default=C.NAME_DEPTH,
        help="only label this many levels deep (1 = orbs only, 0 = all)",
    )
    ap.add_argument("--config", metavar="FILE", help=f"config file (default {C.config_path()})")
    ap.add_argument(
        "--write-config",
        nargs="?",
        const=C.CONFIG_PATH,
        metavar="FILE",
        help="write a commented config with every default, then exit",
    )
    ap.add_argument("--check-config", action="store_true", help="show what your config changes, then exit")
    ap.add_argument("--intel", action="store_true", help="show what attribution lookups have cached, then exit")
    ap.add_argument("--forget-intel", action="store_true", help="delete attribution's cache, then exit")
    args = ap.parse_args()
    if args.intel or args.forget_intel:
        from . import intel

        print(intel.forget() if args.forget_intel else intel.cache_report())
        sys.exit(0)
    if args.write_config:
        sys.exit(write_config(args.write_config))
    if args.check_config:
        sys.exit(check_config())
    locale.setlocale(locale.LC_ALL, "")
    try:
        curses.wrapper(run, args)
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write("\033[?1003l\033[?1002l")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
