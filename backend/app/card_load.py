"""How much of the graphics card's computing time other programs take, from Windows' "GPU Engine" counters
(Task Manager's figures, one per process and engine of the card). This server and its engine worker are
left out by process id: a run's own load is never another program's.

The counters stay open for the server's life: opening them costs about 0.5 s, once, a reading about
1 ms. A reading is the average since the one before it. transcribe._RunCard takes them, on its thread."""

from __future__ import annotations

import ctypes
import os
import re
import threading
from collections import defaultdict
from typing import Iterable, Optional

_NAME = re.compile(r"pid_(\d+)_luid_(\w+)_phys_(\d+)_eng_(\d+)_engtype_(.*)", re.I)
# Engines that play, record or copy: a run doesn't compute on them, so a program using one doesn't slow it.
_NOT_COMPUTING = ("video", "copy")


class _Value(ctypes.Structure):
    _fields_ = [("status", ctypes.c_ulong), ("pad", ctypes.c_ulong), ("value", ctypes.c_double)]


class _Item(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p), ("value", _Value)]


_lock = threading.Lock()
_query: Optional[ctypes.c_void_p] = None
_counter = ctypes.c_void_p()


def _read() -> list[tuple[str, float]]:
    """Every process's use of every engine, in percent since the reading before: [(name, percent)].
    Empty at the first reading, and where the counters can't be read (not Windows)."""
    global _query
    if os.name != "nt":
        return []
    pdh = ctypes.WinDLL("pdh")
    with _lock:
        if _query is None:
            query = ctypes.c_void_p()
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
                return []
            if pdh.PdhAddEnglishCounterW(query, "\\GPU Engine(*)\\Utilization Percentage", None, ctypes.byref(_counter)):
                pdh.PdhCloseQuery(query)
                return []
            _query = query
        size, n = ctypes.c_ulong(0), ctypes.c_ulong(0)
        array = lambda buf: pdh.PdhGetFormattedCounterArrayW(     # 0x200: PDH_FMT_DOUBLE
            _counter, 0x200, ctypes.byref(size), ctypes.byref(n), buf) & 0xFFFFFFFF
        if pdh.PdhCollectQueryData(_query) or array(None) != 0x800007D2:   # PDH_MORE_DATA
            return []
        buf = (ctypes.c_byte * size.value)()
        if array(buf):
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_Item))
        return [(items[i].name, items[i].value.value) for i in range(n.value)
                if items[i].value.status in (0, 1)]               # valid, new: not a process that just started


def _cuda_card() -> Optional[str]:
    """The card CUDA works on, as the counters name it (its LUID), or None: this only asks, and before
    PyTorch has started CUDA in this process there is no answer. Device 0 is the one every model here loads on."""
    try:
        cuda = ctypes.WinDLL("nvcuda")
        device, luid, mask = ctypes.c_int(), (ctypes.c_uint32 * 2)(), ctypes.c_uint()
        if cuda.cuDeviceGet(ctypes.byref(device), 0) or cuda.cuDeviceGetLuid(luid, ctypes.byref(mask), device):
            return None
    except (AttributeError, OSError):              # not Windows, no NVIDIA driver
        return None
    return f"0x{luid[1]:08x}_0x{luid[0]:08x}"      # Windows keeps the low half first


def share_of_others(readings: Iterable[tuple[str, float]], own: int, worker: Optional[int] = None,
                    card: Optional[str] = None) -> Optional[float]:
    """The other programs' share of the card this server (process `own`) works on, in percent: their use
    of each computing engine added up, and the busiest engine counts, as in Task Manager. None when
    `own` uses no card: which one it will work on isn't known then. A PC with a second graphics chip can
    list `own` on both: `card` (_cuda_card) says which one counts. Without it both do; NVIDIA's figure, for the
    right card, must agree before a run warns (transcribe.others_busy)."""
    found = [(int(m[1]), (m[2].lower(), m[3]), m[4], m[5].lower(), v) for name, v in readings if (m := _NAME.match(name))]
    cards = {c for pid, c, *_ in found if pid == own}
    if not cards:
        return None
    cards = {c for c in cards if c[0] == card} or cards
    engines: dict = defaultdict(float)
    for pid, c, engine, kind, v in found:
        if c in cards and pid not in (own, worker) and not kind.startswith(_NOT_COMPUTING):
            engines[c, engine] += v
    return min(100.0, max(engines.values(), default=0.0))


def others(worker: Optional[int] = None) -> Optional[float]:
    """share_of_others for this process and its engine `worker` (a process id), since the reading before;
    None when it can't be read."""
    return share_of_others(_read(), os.getpid(), worker, _cuda_card())
