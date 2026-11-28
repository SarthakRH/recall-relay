"""Child process for bounded photo decoding (T08). Never imported by the web process.

Run as ``python -E -s -m common.image_worker <memory_limit_bytes>`` (see ``common.image_sandbox``).
It imports its trusted code, then limits its own memory, and only then reads untrusted bytes
from stdin. If the limit cannot be applied and confirmed, it exits ``EXIT_NO_LIMIT`` without
reading or decoding anything. The derivative is written to stdout; nothing else is.

Limits: Windows uses a Job Object with ``JOB_OBJECT_LIMIT_PROCESS_MEMORY`` (committed memory of
this process). Linux uses ``RLIMIT_AS`` (address space). Other platforms are refused.
"""

import sys

EXIT_OK = 0
EXIT_INVALID_IMAGE = 10
EXIT_NO_LIMIT = 11
EXIT_MEMORY = 12
EXIT_INPUT = 13

_job_handle = None  # Kept open for the life of the process: closing it would end the limit.


class LimitUnavailable(Exception):
    pass


def apply_memory_limit(limit_bytes: int) -> None:
    """Limit this process's memory and confirm the limit is in force, or raise LimitUnavailable."""
    if limit_bytes <= 0:
        raise LimitUnavailable("limit must be positive")
    if sys.platform == "win32":
        _apply_windows_job_limit(limit_bytes)
    elif sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))
        if resource.getrlimit(resource.RLIMIT_AS) != (limit_bytes, limit_bytes):
            raise LimitUnavailable("RLIMIT_AS did not take effect")
    else:
        raise LimitUnavailable(f"no enforced memory limit on {sys.platform}")


def _apply_windows_job_limit(limit_bytes: int) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]  # fmt: skip

    class BASIC_LIMITS(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class EXTENDED_LIMITS(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BASIC_LIMITS),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    job_object_extended_limit_information = 9
    limit_process_memory = 0x00000100
    limit_kill_on_job_close = 0x00002000

    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
    ]  # fmt: skip
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise LimitUnavailable(f"CreateJobObject failed ({ctypes.get_last_error()})")
    info = EXTENDED_LIMITS()
    info.BasicLimitInformation.LimitFlags = limit_process_memory | limit_kill_on_job_close
    info.ProcessMemoryLimit = limit_bytes
    if not kernel32.SetInformationJobObject(
        job, job_object_extended_limit_information, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise LimitUnavailable(f"SetInformationJobObject failed ({ctypes.get_last_error()})")
    if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
        raise LimitUnavailable(f"AssignProcessToJobObject failed ({ctypes.get_last_error()})")
    check = EXTENDED_LIMITS()
    if (
        not kernel32.QueryInformationJobObject(
            job, job_object_extended_limit_information, ctypes.byref(check), ctypes.sizeof(check), None
        )
        or check.ProcessMemoryLimit != limit_bytes
        or not (check.BasicLimitInformation.LimitFlags & limit_process_memory)
    ):
        raise LimitUnavailable("the job memory limit could not be confirmed")
    global _job_handle
    _job_handle = job


def main(argv) -> int:
    try:
        limit = int(argv[1])
    except (IndexError, ValueError):
        return EXIT_NO_LIMIT
    # Trusted imports happen before the limit, so the limit budgets the decode itself.
    from common.image_preparation import InvalidEvidenceImage, prepare_evidence_image
    from common.storage import MAX_OBJECT_BYTES

    try:
        apply_memory_limit(limit)
    except (LimitUnavailable, OSError, ValueError) as exc:
        sys.stderr.write(f"memory limit unavailable: {exc}\n")
        return EXIT_NO_LIMIT
    data = sys.stdin.buffer.read(MAX_OBJECT_BYTES + 1)
    if not data or len(data) > MAX_OBJECT_BYTES:
        return EXIT_INPUT
    try:
        prepared = prepare_evidence_image(data)
    except InvalidEvidenceImage:
        return EXIT_INVALID_IMAGE
    except MemoryError:
        return EXIT_MEMORY
    sys.stdout.buffer.write(prepared)
    sys.stdout.buffer.flush()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
