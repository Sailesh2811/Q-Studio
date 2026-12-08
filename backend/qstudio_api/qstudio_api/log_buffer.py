"""The server's own log, for the Output tab: the last lines in memory, read with ``GET /v1/log?after=<seq>``.

A logging handler on the root logger keeps INFO and above from Qaulium Studio's loggers (``qstudio.*``)
and WARNING and above from everything else, each with a sequence number, so the window can ask for
"everything after the last line I have". Lines go through the same redaction as the server's text logs
(``telemetry.RedactFilter``). Nothing is written to disk and nothing leaves the computer.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

MAX_LINES = 2000


class LogBuffer(logging.Handler):
    def __init__(self, maxlen: int = MAX_LINES) -> None:
        super().__init__(level=logging.INFO)
        self._lines: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._seq = 0
        self._lock2 = threading.Lock()
        self.setFormatter(logging.Formatter("%(message)s"))

    def filter(self, record: logging.LogRecord) -> bool:  # type: ignore[override]
        if record.levelno < logging.WARNING and not record.name.startswith("qstudio"):
            return False
        return super().filter(record)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = self.format(record)
        except Exception:  # noqa: BLE001 - a bad log call must not break the request that made it
            return
        level = "error" if record.levelno >= logging.ERROR else "warn" if record.levelno >= logging.WARNING else "info"
        with self._lock2:
            self._seq += 1
            self._lines.append({"seq": self._seq, "t": record.created, "level": level, "logger": record.name, "text": text})

    def since(self, after: int, limit: int = 500) -> dict[str, Any]:
        with self._lock2:
            lines = [x for x in self._lines if x["seq"] > after][:limit]
            return {"lines": lines, "last": self._seq, "now": time.time()}


_buffer: LogBuffer | None = None


def install() -> LogBuffer:
    """Attach the buffer once per process (idempotent), and let Qaulium Studio's INFO lines reach it."""
    global _buffer
    if _buffer is None:
        from .telemetry import RedactFilter

        _buffer = LogBuffer()
        _buffer.addFilter(RedactFilter())
        logging.getLogger().addHandler(_buffer)
        studio = logging.getLogger("qstudio")
        if studio.level == logging.NOTSET or studio.level > logging.INFO:
            studio.setLevel(logging.INFO)
    return _buffer
