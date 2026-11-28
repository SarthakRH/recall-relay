"""Container and process healthcheck for RecallRelay services.

Evaluates process/progress health without enqueuing dummy jobs into the database.
- Worker: checks atomic heartbeat file freshness, process liveness, slot responsiveness, and thread status.
- API: checks local /api/v1/health/live endpoint.
"""

import json
import os
import sys
import time
import urllib.request

_WINDOWS = os.name == "nt"
_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def pid_alive(pid: int) -> bool:
    """Non-destructive liveness probe; any error counts as not alive.

    POSIX uses signal 0. On Windows signal 0 is CTRL_C_EVENT, so `os.kill(pid, 0)` interrupts the whole
    console process group (other values call TerminateProcess); the process is queried through the Win32
    API instead (a process that genuinely exited with code 259 reads as alive).
    """
    if pid <= 0:
        return False
    if not _WINDOWS:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def check_worker() -> int:
    hb_path = os.environ.get("WORKER_HEARTBEAT_FILE", "/tmp/worker_heartbeat")
    if not os.path.exists(hb_path):
        return 1

    try:
        with open(hb_path, encoding="utf-8") as f:
            data = json.load(f)

        now = time.time()
        hb_ts = float(data.get("timestamp", 0))
        # Heartbeat must be updated within the last 15 seconds
        if now - hb_ts > 15.0:
            return 1

        # Process PID must exist and be running
        pid = int(data.get("pid", 0))
        if pid <= 0 or not pid_alive(pid):
            return 1

        # Status must be healthy
        if data.get("status") != "healthy":
            return 1

        # Slot activity includes successful lease renewal during a long-running handler.
        # The producer accounts for configured heartbeat intervals; legacy files use 45s.
        slot_stale = float(data.get("slot_stale_seconds", 45.0))
        slots_silence = data.get("slots_silence_seconds", {})
        if not slots_silence or not 0 < slot_stale < float("inf"):
            return 1
        if any(not 0 <= float(silence) <= slot_stale for silence in slots_silence.values()):
            return 1

        # Threads list must exist and not be empty
        threads = data.get("threads", [])
        if not threads:
            return 1

        return 0
    except Exception:
        return 1


def check_api() -> int:
    url = os.environ.get("HEALTH_URL", "http://127.0.0.1:8000/api/v1/health/live")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "RecallRelay-HealthCheck/1.0"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            if resp.getcode() == 200:
                return 0
            return 1
    except Exception:
        return 1


def main() -> int:
    role = os.environ.get("PROCESS_ROLE", "api")
    if role == "worker":
        return check_worker()
    elif role == "migrate":
        return 0
    else:
        return check_api()


if __name__ == "__main__":
    sys.exit(main())
