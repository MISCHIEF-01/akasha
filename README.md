```
          ___________________________________________________________________________________________________
      
                db          `7MMF' `YMM'           db           .M"""bgd     `7MMF'  `7MMF'          db      
               ;MM:           MM   .M'            ;MM:         ,MI    "Y       MM      MM           ;MM:     
              ,V^MM.          MM .d"             ,V^MM.        `MMb.           MM      MM          ,V^MM.    
             ,M  `MM          MMMMM.            ,M  `MM          `YMMNq.       MMmmmmmmMM         ,M  `MM    
             AbmmmqMA         MM  VMA           AbmmmqMA       .     `MM       MM      MM         AbmmmqMA   
            A'     VML        MM   `MM.        A'     VML      Mb     dM       MM      MM        A'     VML  
          .AMA.   .AMMA.    .JMML.   MMb.    .AMA.   .AMMA.    P"Ybmmd"      .JMML.  .JMML.    .AMA.   .AMMA.
      
          ___________________________________________________________________________________________________
```                                                                                                   
<h2 style="text-align:center;">AKASHA</h2>                                                                                             
A Linux radial menu process + network monitor for the terminal.

<p align="center">
  <img src="docs/procmenu1.gif" width="49%" alt="the process view: the focused process at the center, its children circling it as orbs and theirs as motes">
  <img src="docs/procmenu2.gif" width="49%" alt="the process view with network traffic to remote hosts">
</p>
<p align="center">
  <img src="docs/netmenu1.gif" width="49%" alt="the network view: hosts placed by latency, with the routes traced to them hop by hop">
  <img src="docs/netmenu2.gif" width="49%" alt="the network view with one host selected: its route and who's behind it">
</p>

## RUN IT

```sh
yay -S akasha        # Arch: from the AUR (akasha-git for the latest commit)
pipx install .       # anywhere else: puts `akasha` on your PATH
./bin/akasha         # or straight from a checkout, nothing to install
akasha --help
```

Any AUR helper works (`paru -S akasha`), or build it by hand: `git clone
https://aur.archlinux.org/akasha.git && cd akasha && makepkg -si`. The packages live in
[packaging/arch](packaging/arch).

Needs Python 3.9+ (3.11+ for the config file). Optional extras that light up more features:

| tool | gives you | Arch package |
|---|---|---|
| `ss` | live per-connection rates, rtt, retransmits | `iproute2` (installed by default) |
| `traceroute` (fast) or `tracepath` | the hop tree in the network view | `traceroute` / `iputils` |
| `ping` | latency for the devices on your lan | `iputils` (installed by default) |
| `nmap` | `L` subnet sweep and `O` port scan (both ask first) | `nmap` |
| `journalctl` (or a readable `dmesg`) | the log pane: kernel messages, a selected process's own, your network daemons' | `systemd` |
| NVIDIA driver (`libnvidia-ml`) | GPU system stats, per-process GPU % / VRAM, gpu sort, rays | `nvidia-utils` |
| a `.mmdb` geo / ASN database | city and network for remote hosts, offline (see attribution below) | DB-IP lite or GeoLite2 |
| `geoiplookup` | country for remote hosts, offline, when there's no `.mmdb` | `geoip` + `geoip-database` |
| root | open files, ports, PSS memory and sockets for *other users'* processes | - |

## CONTRIBUTE

Issues and pull requests are welcome. Before sending one: `ruff format . && ruff check .` (settings
in `pyproject.toml`) and `python3 tests/run_all.py`. If you change something visual, add a check
that measures it on the screen - [tests/README.md](tests/README.md) shows how.

## LICENSE

MIT - see [LICENSE](LICENSE).

The gazetteer in `akasha/places.tsv.gz` is built from [OurAirports](https://ourairports.com) (public
domain) and [GeoNames](https://www.geonames.org) (cities; CC BY 4.0). Facility addresses come from
[PeeringDB](https://www.peeringdb.com), fetched by each install for its own use and not redistributed.
