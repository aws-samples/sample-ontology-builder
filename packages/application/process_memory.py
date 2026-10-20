"""This process's memory, as a long-lived worker reads it between its jobs.

A warm Lambda container keeps one interpreter for many invocations: what one leaves
reachable, and what its allocator keeps after it is freed, is the next one's to start
from. Its "Max Memory Used" never falls; an invocation that starts near the function's
limit thrashes and times out without a word (eval-20261020133620: 2955 to 4094 MB of
4096 over eight chained waves, the last silent for 800 s)."""

import contextlib
import ctypes
import gc
import os
import resource
import sys


def peak_mb() -> int:
    """The process's peak resident memory (ru_maxrss: KiB on Linux, bytes on macOS)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak / (1024 * 1024 if sys.platform == "darwin" else 1024))


def resident_mb() -> int:
    """The process's resident memory now (Linux: /proc/self/statm); elsewhere its peak."""
    try:
        with open("/proc/self/statm") as statm:
            pages = int(statm.read().split()[1])
    except OSError, IndexError, ValueError:
        return peak_mb()
    return int(pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024))


def limit_mb() -> int | None:
    """The function's memory (AWS_LAMBDA_FUNCTION_MEMORY_SIZE); None outside Lambda."""
    configured = os.environ.get("AWS_LAMBDA_FUNCTION_MEMORY_SIZE", "")
    return int(configured) if configured.isdigit() and int(configured) > 0 else None


def share_used() -> float:
    """The share of the function's memory resident now (0 where there is no limit)."""
    limit = limit_mb()
    return resident_mb() / limit if limit else 0.0


def release() -> None:
    """Free what is unreachable, and hand the allocator's free pages back to the system
    (glibc keeps a freed heap otherwise: the next invocation would start from it)."""
    gc.collect()
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError, AttributeError):
            ctypes.CDLL("libc.so.6").malloc_trim(0)
