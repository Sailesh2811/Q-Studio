"""Running tools safely: never a shell, always a timeout, output always capped."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from typing import Any

MAX_OUTPUT = 512 * 1024


class ToolError(RuntimeError):
    """A tool could not be run; ``code`` is machine readable, the message says what to do."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def resolve(exe: str, *, extra_dirs: list[str] | None = None) -> str | None:
    """The absolute path of an executable named or pathed by ``exe``, or None.

    A name is looked up on PATH; a path must be a file. The value is never split or expanded, so
    spaces and shell metacharacters in it are just characters."""
    if not isinstance(exe, str) or not exe or "\x00" in exe:
        return None
    if os.path.dirname(exe) or os.path.isabs(exe):
        return os.path.abspath(exe) if os.path.isfile(exe) else None
    found = shutil.which(exe)
    if found:
        return os.path.abspath(found)
    for d in extra_dirs or []:
        found = shutil.which(exe, path=d)
        if found:
            return os.path.abspath(found)
    return None


def run(argv: list[str], *, input_text: str | None = None, timeout: float = 10.0, cwd: str | None = None,
        env: dict[str, str] | None = None, cap: int = MAX_OUTPUT) -> dict[str, Any]:
    """Run ``argv`` (a list, shell=False). Returns exit code, decoded output (capped) and timing.

    Raises ToolError when the program cannot be started. A non-zero exit or a timeout is a result, not
    an exception, because a compiler exits non-zero precisely when it has something to tell us."""
    if not argv or not all(isinstance(a, str) and "\x00" not in a for a in argv):
        raise ToolError("bad-argv", "the command line must be a list of strings without NUL characters")
    if sys.platform == "win32" and argv[0].lower().endswith((".bat", ".cmd")):
        raise ToolError("batch-file", f"{argv[0]} is a batch file; Windows runs those through cmd.exe, which would interpret special characters in the arguments. Point to the real executable instead")
    merged = dict(os.environ)
    merged.update(env or {})
    merged.setdefault("LC_ALL", "C")  # compilers print English, so the parsers match
    started = time.perf_counter()
    try:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, env=merged, shell=False)
    except FileNotFoundError as exc:
        raise ToolError("not-found", f"cannot start {argv[0]}: {exc}") from exc
    except OSError as exc:
        raise ToolError("cannot-start", f"cannot start {argv[0]}: {exc}") from exc
    timed_out = False
    try:
        out, err = p.communicate(input_text.encode("utf-8", "replace") if input_text is not None else None, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        p.kill()
        out, err = p.communicate()
    truncated = len(out) > cap or len(err) > cap
    return {
        "exitCode": None if timed_out else p.returncode,
        "timedOut": timed_out,
        "stdout": out[:cap].decode("utf-8", "replace"),
        "stderr": err[:cap].decode("utf-8", "replace"),
        "truncated": truncated,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }
