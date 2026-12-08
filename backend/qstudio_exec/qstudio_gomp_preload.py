"""Make native quantum libraries loadable on recent glibc (Linux only).

glibc reserves only a small surplus (512 bytes by default) of static TLS for
libraries loaded after start-up. Qiskit's Rust extension, qiskit-aer's bundled
libgomp and pennylane-lightning's bundled libgomp all need some, so once NumPy
has loaded, importing them fails with "cannot allocate memory in static TLS
block" (seen on glibc 2.43). The root fix is the glibc tunable
``glibc.rtld.optional_static_tls``, which must be set before the process
starts. This hook — installed as a ``.pth`` file by qstudio-exec, so it runs at
interpreter start-up — therefore:

1. if the tunable is not set, sets it (64 KiB) and re-executes the same
   interpreter with the same arguments, once; the re-executed process then
   removes it from ``os.environ`` again so non-Python child processes start
   with glibc defaults (Python children re-apply it the same way);
2. if re-executing is impossible or disabled, falls back to preloading the
   bundled libgomp copies early, which is enough for Qiskit + Aer alone.

``GLIBC_TUNABLES`` is read by glibc itself, so this hook works through the
process environment; it is not a setting. If the tunable is already set, the
hook does nothing.
"""

import os
import sys

TUNABLE = "glibc.rtld.optional_static_tls"
TLS_BYTES = 65536

#: Packages that bundle their own libgomp in ``<package>.libs``.
PACKAGES = ("qiskit_aer", "pennylane_lightning")


MARK = "_QSTUDIO_TLS_PREVIOUS"


def _reexec_with_tunable() -> bool:
    """Returns False if the tunable could not be applied (caller falls back)."""
    if MARK in os.environ:
        # We re-executed ourselves: the tunable is now in effect for this
        # process (glibc read it at start-up). Restore the original environment
        # so child processes — e.g. Node, whose threads cannot afford the
        # larger TLS reserve — do not inherit it; Python children re-apply it.
        previous = os.environ.pop(MARK)
        if previous:
            os.environ["GLIBC_TUNABLES"] = previous
        else:
            os.environ.pop("GLIBC_TUNABLES", None)
        return True
    current = os.environ.get("GLIBC_TUNABLES", "")
    if TUNABLE in current:
        return True
    argv = getattr(sys, "orig_argv", None)
    if not argv or not sys.executable:
        return False
    os.environ[MARK] = current
    os.environ["GLIBC_TUNABLES"] = f"{current}:{TUNABLE}={TLS_BYTES}" if current else f"{TUNABLE}={TLS_BYTES}"
    try:
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(sys.executable, [sys.executable, *argv[1:]])
    except OSError:
        return False
    return True  # unreachable after a successful exec


def _preload() -> None:
    import ctypes
    from importlib.util import find_spec

    for package in PACKAGES:
        try:
            spec = find_spec(package)
        except Exception:
            continue
        if spec is None or not spec.submodule_search_locations:
            continue
        libs = os.path.join(os.path.dirname(next(iter(spec.submodule_search_locations))), f"{package}.libs")
        if not os.path.isdir(libs):
            continue
        for name in sorted(os.listdir(libs)):
            if name.startswith("libgomp"):
                try:
                    ctypes.CDLL(os.path.join(libs, name), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass
                return  # one copy is all the fallback can afford


def _main() -> None:
    if not sys.platform.startswith("linux"):
        return
    if not _reexec_with_tunable():
        _preload()


_main()
