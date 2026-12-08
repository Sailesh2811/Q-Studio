"""glibc heap settings for a process that runs the NumPy solvers on its main thread (Phase 2.0 M9).

Each solver step allocates and frees a few dozen temporary arrays of one grid (128² float64 = 128 KiB, the
populations nine times that). With glibc's default heap settings, a process stepping on its **main thread**
returns the freed top of the heap to the kernel and takes it back on the next step, so every step pays fresh
page faults. M9 measured ``lbm_flow`` at 128² at 5.45 MLUPS with the defaults and 14.02 MLUPS with these
settings, and the M1 periodic-box case at 5.92 and 16.33 (``bench/multiphysics/m9_mlups.json``,
``docs/BENCHMARKS.md``, "Multiphysics solver"); M1 had measured that case at about 16 in a process whose heap
history happened to avoid the trimming.

``tune_allocator`` raises the mmap threshold to 32 MiB (temporaries come from the heap, not from fresh
mappings) and the trim threshold to 64 MiB (a freed top of up to 64 MiB is kept for the next step). It changes
nothing on other C libraries (musl, macOS, Windows): it then returns ``False`` and the solver runs as before.
``qstudio_api.worker`` calls it when it takes ``sim`` or ``sweep`` runs, which it executes on its main thread.
The in-process runner (``LocalJobs``) runs stages in a thread pool and is left alone.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import sys
from typing import Final

#: mallopt(3) parameter numbers (glibc ``malloc.h``).
_M_TRIM_THRESHOLD: Final = -1
_M_MMAP_THRESHOLD: Final = -3
MMAP_THRESHOLD: Final = 32 * 1024 * 1024
TRIM_THRESHOLD: Final = 64 * 1024 * 1024

_applied: bool | None = None


def tune_allocator() -> bool:
    """Apply the heap settings once per process; ``True`` when glibc accepted both, else ``False``."""
    global _applied
    if _applied is not None:
        return _applied
    _applied = False
    if not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
        mallopt = libc.mallopt
    except (OSError, AttributeError):  # not glibc (musl has no mallopt)
        return False
    mallopt.argtypes = [ctypes.c_int, ctypes.c_int]
    mallopt.restype = ctypes.c_int
    _applied = bool(mallopt(_M_MMAP_THRESHOLD, MMAP_THRESHOLD)) and bool(mallopt(_M_TRIM_THRESHOLD, TRIM_THRESHOLD))
    return _applied
