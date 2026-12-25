"""Windows readings: RAM, per-process GPU memory and logged-in sessions. Standard library only.

Every reader fails soft (returns None or raises OSError) so the service keeps running on a PC
where a counter is missing; the caller decides what an unreadable value means.
"""

import ctypes
import re
import shutil
import subprocess

NO_WINDOW = 0x08000000


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
        (n, ctypes.c_ulonglong)
        for n in (
            "ullTotalPhys",
            "ullAvailPhys",
            "ullTotalPageFile",
            "ullAvailPageFile",
            "ullTotalVirtual",
            "ullAvailVirtual",
            "ullAvailExtendedVirtual",
        )
    ]


def memory():
    """(available physical RAM in GB, commit charge in %)."""
    m = _MemStatus()
    m.dwLength = ctypes.sizeof(_MemStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / 2**30, 100.0 * (1 - m.ullAvailPageFile / m.ullTotalPageFile)


class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_ulong), ("largeValue", ctypes.c_longlong)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhValue)]


def _pdh_values(path):
    """{instance name: value} for a wildcard performance counter, read with the Windows PDH API."""
    pdh = ctypes.WinDLL("pdh")
    query, counter = ctypes.c_void_p(), ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
        raise OSError("PdhOpenQuery failed")
    try:
        if pdh.PdhAddEnglishCounterW(query, ctypes.c_wchar_p(path), None, ctypes.byref(counter)):
            raise OSError("PdhAddEnglishCounter failed: " + path)
        if pdh.PdhCollectQueryData(query):
            raise OSError("PdhCollectQueryData failed")
        size, count = ctypes.c_ulong(0), ctypes.c_ulong(0)
        pdh.PdhGetFormattedCounterArrayW(
            counter, 0x400, ctypes.byref(size), ctypes.byref(count), None
        )
        buf = (ctypes.c_byte * size.value)()
        if pdh.PdhGetFormattedCounterArrayW(
            counter, 0x400, ctypes.byref(size), ctypes.byref(count), buf
        ):
            raise OSError("PdhGetFormattedCounterArray failed")
        items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
        return {items[i].szName: items[i].FmtValue.largeValue for i in range(count.value)}
    finally:
        pdh.PdhCloseQuery(query)


def gpu_memory():
    """Dedicated GPU memory in GB: ({pid: GB used by that process}, GB used on the busiest adapter).

    Windows' own counters, so any GPU vendor works. (None, None) when they cannot be read.
    """
    try:
        per_pid = {}
        for name, v in _pdh_values(r"\GPU Process Memory(*)\Dedicated Usage").items():
            m = re.match(r"pid_(\d+)_", name or "")
            if m:
                per_pid[int(m.group(1))] = per_pid.get(int(m.group(1)), 0.0) + v / 2**30
        adapters = _pdh_values(r"\GPU Adapter Memory(*)\Dedicated Usage")
        return per_pid, max(adapters.values()) / 2**30 if adapters else 0.0
    except Exception:
        return None, None


def vram_total_gb():
    """Size of the biggest GPU in GB from nvidia-smi, or None (other vendors: set vram_total_gb in the config)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=NO_WINDOW,
        ).stdout
        return round(max(float(x) for x in out.split()) / 1024, 1)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


# ---- sessions (who is logged in on this PC) ------------------------------------------------------------------------


class _SessionInfo(ctypes.Structure):
    _fields_ = [
        ("SessionId", ctypes.c_ulong),
        ("pWinStationName", ctypes.c_wchar_p),
        ("State", ctypes.c_int),
    ]


class _WtsInfo(ctypes.Structure):  # WTSINFOW
    _fields_ = (
        [("State", ctypes.c_int), ("SessionId", ctypes.c_ulong)]
        + [(n, ctypes.c_ulong) for n in ("ib", "ob", "if_", "of", "icb", "ocb")]
        + [
            ("WinStationName", ctypes.c_wchar * 32),
            ("Domain", ctypes.c_wchar * 17),
            ("UserName", ctypes.c_wchar * 21),
        ]
        + [
            (n, ctypes.c_longlong)
            for n in ("Connect", "Disconnect", "LastInput", "Logon", "Current")
        ]
    )


WTS_ACTIVE, WTS_DISCONNECTED, _WTS_SESSION_INFO = 0, 4, 24


def sessions():
    """[(session id, user name, state, last-seen unix time or None)] from the Windows session API.

    state is WTS_ACTIVE at the screen and WTS_DISCONNECTED when switched away (fast user switching).
    Raises OSError when the API is unavailable.
    """
    wts = ctypes.WinDLL("wtsapi32")
    arr, n, out = ctypes.POINTER(_SessionInfo)(), ctypes.c_ulong(), []
    if not wts.WTSEnumerateSessionsW(None, 0, 1, ctypes.byref(arr), ctypes.byref(n)):
        raise OSError("WTSEnumerateSessions failed")
    try:
        for i in range(n.value):
            sid, buf, ln = arr[i].SessionId, ctypes.c_wchar_p(), ctypes.c_ulong()
            if not wts.WTSQuerySessionInformationW(
                None, sid, _WTS_SESSION_INFO, ctypes.byref(buf), ctypes.byref(ln)
            ):
                continue
            try:
                inf = ctypes.cast(buf, ctypes.POINTER(_WtsInfo)).contents
                times = [
                    (v - 116444736000000000) / 1e7 for v in (inf.Disconnect, inf.LastInput) if v
                ]
                if inf.UserName:
                    out.append((sid, inf.UserName, inf.State, max(times) if times else None))
            finally:
                wts.WTSFreeMemory(buf)
    finally:
        wts.WTSFreeMemory(arr)
    return out
