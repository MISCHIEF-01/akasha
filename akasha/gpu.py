"""
the gpu, through NVIDIA's own management library (libnvidia-ml, what nvidia-smi is built on) via
ctypes: no subprocess, no dependency, a few ms per sample on a background thread. whole-card
stats for the system stats panel, and per-process gpu% + vram so processes can sort, label and glow by it.
nvidia only for now; without the driver this just reports nothing.
"""

import collections
import ctypes
import threading
import time

from .config import GPU, HIST_LEN, INTERVAL

c_uint, c_ull = ctypes.c_uint, ctypes.c_ulonglong
NVML_ERROR_INSUFFICIENT_SIZE = 7


class _Util(ctypes.Structure):
    _fields_ = [("gpu", c_uint), ("memory", c_uint)]


class _Mem(ctypes.Structure):
    _fields_ = [("total", c_ull), ("free", c_ull), ("used", c_ull)]


class _ProcSample(ctypes.Structure):
    _fields_ = [
        ("pid", c_uint),
        ("timeStamp", c_ull),
        ("smUtil", c_uint),
        ("memUtil", c_uint),
        ("encUtil", c_uint),
        ("decUtil", c_uint),
    ]


class _ProcInfo(ctypes.Structure):
    _fields_ = [("pid", c_uint), ("usedGpuMemory", c_ull), ("gpuInstanceId", c_uint), ("computeInstanceId", c_uint)]


class Nvml:
    """the first nvidia card, or has=False"""

    def __init__(self):
        self.has, self.name = False, None
        try:
            self.lib = ctypes.CDLL("libnvidia-ml.so.1")
            if self.lib.nvmlInit_v2() != 0:
                return
            n = c_uint()
            self.h = ctypes.c_void_p()
            if (
                self.lib.nvmlDeviceGetCount_v2(ctypes.byref(n))
                or not n.value
                or self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self.h))
            ):
                return
            buf = ctypes.create_string_buffer(96)
            self.lib.nvmlDeviceGetName(self.h, buf, 96)
            self.name = buf.value.decode(errors="replace").replace("NVIDIA ", "").replace("GeForce ", "")
            self.has = True
        except (OSError, AttributeError):
            pass
        self._seen = 0

    def card(self):
        """{util, membus, vram_used, vram_total, temp, power, power_limit} - fields it can't read stay None"""
        L, h, out = self.lib, self.h, {}
        u, m, t, pw, lim = _Util(), _Mem(), c_uint(), c_uint(), c_uint()
        if L.nvmlDeviceGetUtilizationRates(h, ctypes.byref(u)) == 0:
            out["util"], out["membus"] = float(u.gpu), float(u.memory)
        if L.nvmlDeviceGetMemoryInfo(h, ctypes.byref(m)) == 0:
            out["vram_used"], out["vram_total"] = m.used, m.total
        if L.nvmlDeviceGetTemperature(h, 0, ctypes.byref(t)) == 0:
            out["temp"] = t.value
        if L.nvmlDeviceGetPowerUsage(h, ctypes.byref(pw)) == 0:
            out["power"] = pw.value / 1000
        if L.nvmlDeviceGetEnforcedPowerLimit(h, ctypes.byref(lim)) == 0:
            out["power_limit"] = lim.value / 1000
        return out

    def procs(self):
        """{pid: (gpu% of the card, vram bytes)} for everything using it"""
        L, h, out = self.lib, self.h, {}
        for fn in ("nvmlDeviceGetGraphicsRunningProcesses_v3", "nvmlDeviceGetComputeRunningProcesses_v3"):
            cnt, arr = c_uint(256), (_ProcInfo * 256)()
            if getattr(L, fn)(h, ctypes.byref(cnt), arr) == 0:
                for p in arr[: cnt.value]:
                    vram = p.usedGpuMemory if p.usedGpuMemory < (1 << 62) else 0
                    out[p.pid] = (0.0, max(vram, out.get(p.pid, (0.0, 0))[1]))
        cnt = c_uint(0)
        since = c_ull(self._seen)
        if (
            L.nvmlDeviceGetProcessUtilization(h, None, ctypes.byref(cnt), since) == NVML_ERROR_INSUFFICIENT_SIZE
            and cnt.value
        ):
            arr = (_ProcSample * cnt.value)()
            if L.nvmlDeviceGetProcessUtilization(h, arr, ctypes.byref(cnt), since) == 0:
                acc = collections.defaultdict(list)
                for s in arr[: cnt.value]:
                    acc[s.pid].append(s.smUtil)
                    self._seen = max(self._seen, s.timeStamp)
                for pid, v in acc.items():
                    out[pid] = (sum(v) / len(v), out.get(pid, (0.0, 0))[1])
        return out


class GpuMon:
    """samples the card every INTERVAL on its own thread; the frame just reads the latest snapshot"""

    def __init__(self):
        self.card = {}
        self.procs = {}
        self.hist = collections.deque(maxlen=HIST_LEN)
        self.name = None
        self.has = False
        self._started = False

    def open(self):
        return Nvml()

    def start(self):
        if self._started or not GPU:
            return
        self._started = True
        dev = self.open()
        self.has, self.name = dev.has, dev.name
        if not self.has:
            return

        def loop():
            while True:
                try:
                    card, procs = dev.card(), dev.procs()
                except (OSError, ValueError):
                    card, procs = {}, {}
                self.card, self.procs = card, procs
                if "util" in card:
                    self.hist.append(card["util"])
                time.sleep(INTERVAL)

        threading.Thread(target=loop, daemon=True).start()
