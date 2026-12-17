# tests

These are end-to-end checks. Each one runs the real TUI in a pty, feeds it keys and mouse events the way a terminal would, and reads the screen back through [pyte](https://github.com/selectel/pyte), a terminal emulator written in Python. There are no unit tests. Almost every bug this project has had was visual (teleporting, flicker, wrong colors, lost camera lock), and only a rendered screen shows those.

```
pip install pyte
python3 tests/run_all.py          # everything, ~2.5 min
python3 tests/check_netview.py    # or one at a time
```

Each check prints `ok` / `FAIL` lines with the numbers it measured and exits non-zero if anything failed.

| check | what it covers | needs |
|---|---|---|
| `check_splash.py` | the intro: loading art all in the structure color but its message, then the root disc materializing smoothly from the middle out and never past its own border, no explosion glyphs | — |
| `check_smoke.py` | draws, no teleporting between snapshots, disc is clear, help, clean quit | nothing |
| `check_states.py` | zombie / stopped labels, Σ rollups, kill prompt + cancel, death animation, leak banner + `!` ack | — |
| `check_births.py` | birth twinkle in green, death burst in red | — |
| `check_tracking.py` | camera lock holds a fast mote still; wheel keeps the lock, panning breaks it | — |
| `check_netview.py` | quiet-mode arrows, zoom into the network view, tab hosts, ↑↓ hops, route hiding, the route in play bright with its lights moving (on a hop, only that one), zoom-out room | — |
| `check_netlayout.py` | network-view route shape on a 16-host net: nothing steps back toward home, no turn > 120° at a hop, nodes ≥ 2 rows apart, labels clear, layout holds still, and at every zoom each host sits on its latency ring | — |
| `check_intel.py` | attribution: country codes on labels (local `.mmdb`, then Cymru), the info panel's AS / owner / place / netblock / abuse / Shodan lines, registry and Shodan asked only for the settled selection, never for private addresses, nothing with `I` off, hops placed by router name or latency, the disk cache reused by the next run, PeeringDB's building list fetched once (never with `I` off) and cached | — |
| `check_routes.py` | network-view routes are connected lines: level / upright / rounded turns / forks only, no `╱╲`, every cell's ends join a neighbour, a body or a label | — |
| `check_lan.py` | LAN devices as △ / ▲ in one slice, named by mDNS / NetBIOS (after a sweep) / maker / `private`, router stays a hop, no-ping band, `O` / `L` ask first, cancel sends nothing, remote hosts refused | — |
| `check_wakes.py` | wakes on motes only: a 100%-CPU orb has none, its 100%-CPU mote does (one frozen frame: `•∙` cells on each hot body's own ring, bodies and labels taken out via the dump) | — |
| `check_gpu.py` | GPU system stats, rays on GPU-busy bodies (exactly the ones nothing covers), `G` labels with Σ, gpu in the sort cycle, info panel | — |
| `check_logs.py` | log pane: kernel tail with red errors / bold warnings, narrow at rest and whole lines on hover, `j`, a selected process's journal + kernel lines naming it (subtree with Σ), stays put on select, clicks don't fall through, gives way to the info panel on a short terminal | — |
| `check_netlog.py` | the network view's log, in the process pane's spot: daemon lines shortened and chatter dropped, link kernel lines only, connections open/close, folded trace burst, bold latency spike, hover widens it, sweep / name / scan events, a selected host / hop / device filters it, the top three lines fade, `J` / click selects it, `w` `s` `W` `S` and the wheel scroll it and it holds still while scrolled, `Esc` gives `w` back to panning | — |
| `check_lightning.py` | traffic strikes and flickers, not a steady glow | — |
| `check_panels.py` | `PANELS = "left"`: the stats stack in one column, the log pane under them, the map centered to their right behind a divider, gliding back to the middle (in steps) when they're switched off; `"corners"` keeps the corners, boxed | — |
| `check_keys.py` | `[keybindings]` moves a key: `--check-config` lists it (and what lost its key), the key bar and `?` show it, the new key acts and the old one doesn't, `q` can't be moved; `?` fits above the status bar at 160×48; `[starting_state]` sets how the switches start | python 3.11+ |
| `check_config.py` | `--write-config` / `--check-config`, aliases, typo suggestions, type errors | python 3.11+ |

## fixtures

`tests/fixtures/` holds the processes and fake data the checks run against. Each fixture renames itself with `prctl` so it shows up under a readable name.

- `procs.py`: a tree that misbehaves on purpose: `leaker` (+8MB/s), `burner` (100% CPU with 3 motes), `zombie_dad` (an unreaped zombie), `fatso` (300MB RSS) and `stopme` (stopped with SIGSTOP).
- `wakes.py`: an orb and a mote both at 100% CPU, plus a cool mote and a cool orb, for wakes.
- `fakegpu.py`: runs akasha with a stand-in NVIDIA card that hands out GPU use by process name (`hotorb` 60%, `hotmote` 10%, `coolorb` VRAM only). Pair it with `wakes.py`.
- `fakelog.py`: runs akasha with a stand-in journal: a fixed kernel log (an error, a warning, a segfault naming `hotmote`'s pid) and journal lines for `hotorb`. Pair it with `wakes.py`.
- `spawner.py`: starts a short-lived `sleep` every second, so birth and death animations run on a loop.
- `tree.py` / `bigtree.py`: trees of about 40 and about 400 processes, for lane splitting and perf.
- `netfix.py`: real sockets: a localhost pair, an HTTPS download from pypi and an idle connection to github. Needs internet access. No check uses it; it's for eyeballing the overlay with real traffic.
- `fakenet.py`: runs akasha with `NetMon` monkeypatched to a fixed 8-host network with hops and RTTs. It's deterministic, needs no network, root or traceroute, and the network checks use it. `FAKENET=big` swaps in a 16-host network shaped like a real home connection (ISP fan-out, ECMP, a LAN host, hosts whose `ss` RTT undercuts their last hop). It also stubs the LAN (neighbour table, ping, nmap) so no check touches your real network: no LAN devices by default, six with `FAKENET=big`; `FAKENET_NMAP_LOG=file` records every nmap call. Its sweep also turns up a sleepy phone (in the kernel's table for a few seconds, never answering ping), a phantom (reported up, never on the wire) and a proxy answer (the router's MAC on an empty address). Traces finish 3s after they're asked, like real ones, and the journal is a stand-in too (NetworkManager lines with their wifi-scan chatter, a kernel link line, interfaces `eth0` / `wlan0`). Attribution's online lookups are always stand-ins under fakenet, each call logged to `FAKEINTEL_LOG`; `FAKEINTEL=1` also treats the documentation ranges as public, serves a `.mmdb` written by `mmdbwrite.py` (a small writer for MaxMind-format files, checked against MaxMind's own reader, pointers and 24/28-bit records included) and gives a few hops router names. `FAKENET_EVENTS=1` makes things happen for the network log: a connection opens at 6s and closes at 12s, and one host's latency jumps 4 → 80ms at 9s. Add `AKASHA_DEBUG_LAYOUT=/some/file.json` to any run to get the exact network-view geometry.

To look at a fixture yourself:

```
python3 tests/fixtures/procs.py &  ./bin/akasha --root $!
python3 tests/fixtures/fakenet.py           # synthetic network, zoom out to see it
```

## tools

- `perf.py [akasha args]`: akasha's own CPU usage and its terminal bytes per second over 10s. On a 400-process tree it should stay in the low single digits.
- `tools/mouse_decode.py`: logs what curses decodes each mouse event as. Run it in your real terminal and click, scroll and drag around. This is how we found that horizontal scroll arrives as `BUTTON3_PRESSED`.

## writing a new check

```python
from tui import Tui, Report, fixture

r = Report("my thing")
with fixture("procs") as root, Tui(["--no-splash", "--root", str(root)]) as t:
    t.pump(2)  # always let it draw first
    t.key("/")
    t.key("fatso\r", 1.0)
    r.check(t.panel_title() == "fatso", "search selects fatso")
r.done()
```

`Tui` gives you `key`, `wheel`, `click`, `drag` and `hover` (a bare pointer move) for input. Its pyte screen also handles SU / SD (`CSI n S` / `T`), which stock pyte drops: ncurses scrolls blocks of lines with them (a log pane gaining a line), and without them those rows read back blank. For reading the screen it has `text` / `map_text`, `status`, `keybar`, `panel_title`, `divider` (the column of the line down the left panels' edge), and `cells(chars)` for per-cell color and bold. pyte reports yellow as `"brown"`.

The checks run on the shipped defaults: `Tui` points akasha at `AKASHA_CONFIG=/nonexistent` unless you set one, so your own config never leaks in. It also gives akasha a scratch cache (`XDG_CACHE_HOME`, seeded with a fresh, empty PeeringDB building list so nothing fetches it), so a check never reads or writes yours. Changing a default shouldn't break a check that isn't about it, so:

- a size or count a check measures comes from the knob, not a literal: `from tui import KNOBS`, then `KNOBS.LOG_LINES` (it's `akasha.config`, loaded with the same config the app gets);
- a check that needs a particular starting state asks for it: a flag (`--namedepth 0`), or `config(log_lines=10)`, which writes a config file with just those knobs for `Tui(env={"AKASHA_CONFIG": ...})`.
