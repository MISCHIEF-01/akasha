"""
the network view's log: what akasha itself watches happen, diffed sample by sample on the main
thread - connections opening and closing, devices on your lan coming and going (and the names they
turn out to have), routes traced and re-routed, latency jumping and settling, sweeps and scans -
merged with the system's own word on your links (LogMon.net_lines). every event carries tags (host
keys, ips) so selecting a host, hop or device narrows the log to what's about it.
"""

import collections
import os
import time

from .config import LAN_SCAN_PORTS

MERGE_SECS = 30.0
SPIKE_X = 2.0
SPIKE_MS = 20.0
SETTLE = 5


class NetLog:
    def __init__(self):
        self.events = collections.deque(maxlen=300)
        self._conns = None
        self._scope = None
        self._last = 0.0
        self._lan = None
        self._up = set()
        self._pending = {}
        self._traces = None
        self._rtt = {}

    def add(self, prio, msg, tags=(), group=None, host=None, port=None):
        """group: events of one kind that tend to come in bursts ("route": opening the view traces
        every host at once) - the unfiltered log folds a burst into one line. host/port: the message's
        "{h}" is that host by whatever name it has when the line is drawn, so a reverse lookup that
        lands after the event still names it"""
        now, tags = time.time(), frozenset(tags)
        for e in list(self.events)[-8:]:
            if (e["msg"], e["tags"], e["host"], e["port"]) == (msg, tags, host, port) and now - e["ts"] < MERGE_SECS:
                e["n"] += 1
                e["ts"] = now
                self.events.remove(e)
                self.events.append(e)
                return
        self.events.append(
            {"ts": now, "prio": prio, "msg": msg, "tags": tags, "n": 1, "group": group, "host": host, "port": port}
        )

    def observe(self, app):
        now = time.monotonic()
        stale = now - self._last > 3 * max(app.interval, 0.5)
        self._last = now
        self._observe_conns(app, stale)
        self._observe_lan(app)
        self._observe_traces(app)
        self._observe_rtt(app)

    def _observe_conns(self, app, stale):
        cur, me = {}, os.getpid()
        for c in app.net.conns:
            if c["kind"] != "remote":
                continue
            p = app.s.procs.get(c["pid"])
            if c["pid"] == me or (p and p.ppid == me):
                continue
            k = (c["pid"], c["rip"], c["rport"])
            if k in cur:
                continue
            old = (self._conns or {}).get(k)
            if old:
                cur[k] = old
                continue
            cur[k] = (p.name if p else str(c["pid"]), app.net.host_key(c["rip"]))
        if self._conns is None or stale or self._scope != app.focus:
            self._conns, self._scope = cur, app.focus
            return
        opened = collections.Counter(cur[k] + (k[1], k[2]) for k in cur.keys() - self._conns.keys())
        closed = collections.Counter(self._conns[k] + (k[1], k[2]) for k in self._conns.keys() - cur.keys())
        for (comm, key, ip, port), n in sorted(opened.items()):
            self.add(6, f"{comm} → {{h}}" + (f" ×{n}" if n > 1 else ""), (key, ip), host=ip, port=port)
        for (comm, key, ip, port), n in sorted(closed.items()):
            self.add(6, f"{comm} closed {{h}}" + (f" ×{n}" if n > 1 else ""), (key, ip), host=ip, port=port)
        self._conns = cur

    def _observe_lan(self, app):
        lan = app.lan
        if lan.subnet is None:
            return
        cur = {
            ip: (lan.label_of(ip, app.net.name_of(ip)), d.get("rtt") is not None) for ip, d in list(lan.devices.items())
        }
        named = lambda ip: cur[ip][0] + (f" ({ip})" if cur[ip][0] != ip else "")
        if self._lan is not None:
            for ip in cur.keys() - self._lan.keys():
                if cur[ip][0] == ip and not self._pending.get(ip):
                    self._pending[ip] = now = time.monotonic()
                if ip in self._pending and cur[ip][0] == ip and time.monotonic() - self._pending[ip] < 4:
                    continue
                self._pending.pop(ip, None)
                self.add(5, f"new device: {named(ip)}", (ip,))
                self._lan[ip] = cur[ip]
            for ip in self._lan.keys() - cur.keys():
                self.add(5, f"{self._lan[ip][0]} left the network", (ip,))
            for ip in cur.keys() & self._lan.keys():
                (was, up0), (now, up1) = self._lan[ip], cur[ip]
                if now != was and was != ip:
                    self.add(6, f"{was} is {now}", (ip,))
                if up0 and not up1:
                    self.add(5, f"{now} stopped answering ping", (ip,))
                elif up1 and not up0 and ip in self._up:
                    rtt = lan.devices.get(ip, {}).get("rtt")
                    self.add(6, f"{now} answering again" + (f", {rtt:.1f}ms" if rtt is not None else ""), (ip,))
                if up1:
                    self._up.add(ip)
            cur = {ip: v for ip, v in cur.items() if ip not in self._pending}
        else:
            self._up = {ip for ip, v in cur.items() if v[1]}
        while not lan.results.empty():
            job = lan.results.get()
            if job[0] == "sweep":
                _, net, found, new, phantoms = job
                self.add(
                    5,
                    f"sweep of {net}: {len(found)} device{'s' if len(found) != 1 else ''} up"
                    + (f", {len(new)} new" if new else "")
                    + (f", {len(phantoms)} unconfirmed (answered, but never on the wire)" if phantoms else ""),
                )
            else:
                _, ip, ports = job
                who = lan.label_of(ip, app.net.name_of(ip))
                if ports is None:
                    self.add(4, f"port scan of {who} failed", (ip,))
                else:
                    shown = ", ".join(f"{p}/{proto} {svc}".strip() for p, proto, svc in ports[:6])
                    self.add(
                        5,
                        f"{who}: "
                        + (
                            shown + (" …" if len(ports) > 6 else "")
                            if ports
                            else f"nothing open in the top {LAN_SCAN_PORTS}"
                        ),
                        (ip,),
                    )
        self._lan = cur

    def _observe_traces(self, app):
        cur = dict(app.net.traces)
        if self._traces is None:
            self._traces = cur
            return
        for ip, (t, hops) in cur.items():
            old = self._traces.get(ip)
            if old and old[0] == t:
                continue
            known = [h for h, _ in hops if h]
            key = app.net.host_key(ip)
            tags = {key, ip, *known}
            if not known:
                continue
            last = next((r for h, r in reversed(hops) if r is not None), None)
            ms = f", {last:.0f}ms" if last is not None else ""
            if old is None:
                self.add(6, f"route to {{h}}: {len(hops)} hops{ms}", tags, group="route", host=ip)
                continue
            was = [h for h, _ in old[1] if h]
            if len(old[1]) != len(hops) or (was[:1] != known[:1]):
                via = next((h for h in known if h not in was), None)
                self.add(
                    5,
                    f"route to {{h}} changed: {len(old[1])} → {len(hops)} hops" + (f", now via {via}" if via else ""),
                    tags | set(was),
                    host=ip,
                )
        self._traces = cur

    def _observe_rtt(self, app):
        for st in app.hosts:
            rtt, key = st.get("rtt"), st["key"]
            if rtt is None or key in ("localhost", "~more"):
                continue
            usual = self._rtt.setdefault(key, [rtt, 0, False])
            name = st.get("name") or key
            if usual[1] < SETTLE:
                usual[0] = min(usual[0], rtt) if usual[1] else rtt
                usual[1] += 1
                continue
            spike = rtt > usual[0] * SPIKE_X and rtt - usual[0] > SPIKE_MS
            if spike and not usual[2]:
                self.add(4, f"{name} latency {usual[0]:.0f} → {rtt:.0f}ms", (key, *st["ips"]))
            elif usual[2] and rtt < usual[0] * 1.3 + 2:
                self.add(6, f"{name} back to {rtt:.0f}ms", (key, *st["ips"]))
            usual[2] = spike or (usual[2] and rtt >= usual[0] * 1.3 + 2)
            if not usual[2]:
                usual[0] += (rtt - usual[0]) * 0.05

    def text(self, e, name):
        msg = e["msg"]
        if e.get("host") is not None:
            h = name(e["host"]) or e["host"]
            if e.get("port") is not None:
                h = f"[{h}]:{e['port']}" if ":" in h else f"{h}:{e['port']}"
            msg = msg.replace("{h}", h)
        return msg + (f" (×{e['n']})" if e["n"] > 1 else "")

    def lines(self, tags, system=(), name=lambda ip: None):
        """[(ts, prio, msg, None, None, "net")] newest last: everything (plus the system's lines) when
        tags is None, else just what's tagged with one of them. name(ip): what to call a host now"""
        out, burst = [], []

        def fold():
            if len(burst) >= 3:
                out.append((burst[-1]["ts"], 6, f"traced {len(burst)} routes", None, None, "net"))
            else:
                out.extend((e["ts"], 6, self.text(e, name), None, None, "net") for e in burst)
            burst.clear()

        for e in self.events:
            if tags is not None and not e["tags"] & tags:
                continue
            if tags is None and e.get("group") == "route" and (not burst or e["ts"] - burst[0]["ts"] < 5):
                burst.append(e)
                continue
            fold()
            if tags is None and e.get("group") == "route":
                burst.append(e)
                continue
            out.append((e["ts"], e["prio"], self.text(e, name), None, None, "net"))
        fold()
        if tags is None:
            out += list(system)
        return sorted(out, key=lambda e: e[0])
