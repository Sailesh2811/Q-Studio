"""An in-memory stand-in for the Redis commands the run queue uses (``qstudio_api.jobs.RedisJobs``).

``fakeredis`` is not a dependency and unit tests never reach a real Redis (the real-Redis tests are in
``tests/integration`` and need Docker). This implements exactly the commands ``RedisJobs`` sends, with the
semantics redis-py exposes with ``decode_responses=True`` (strings in, strings out), and a controllable clock so
key expiry (worker liveness, run leases) can be driven by a test: ``FakeRedis(clock=lambda: now[0])``.

Not a general Redis: no pipelines, no Lua, no blocking reads (``xread`` ignores ``block``), one database.
Every method is guarded by one lock, so the commands are atomic as they are on a Redis server.
"""

from __future__ import annotations

import datetime
import threading
import time
from collections.abc import Callable
from typing import Any

from redis.exceptions import DataError, ResponseError


def _seconds(value: Any, unit: str, scale: float) -> float:
    """An expiry as redis-py accepts it (an int or a timedelta, positive), else redis-py's own DataError: a float
    such as 120.0 is refused there before anything reaches the server, so it is refused here too."""
    if isinstance(value, datetime.timedelta):
        value = int(value.total_seconds() * (1 if unit == "ex" else 1000))
    elif isinstance(value, bool) or not isinstance(value, int):
        raise DataError(f"{unit} must be datetime.timedelta or int")
    if value <= 0:
        raise ResponseError("invalid expire time in 'set' command")
    return value / scale


class FakeRedis:
    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self.clock = clock or time.time
        self._data: dict[str, Any] = {}
        self._expires: dict[str, float] = {}
        self._lock = threading.RLock()
        self._seq = 0
        #: Every command sent, by name (tests assert on the protocol where it matters).
        self.calls: list[str] = []

    # -- internals ------------------------------------------------------------------------------
    def _alive(self, key: str) -> bool:
        exp = self._expires.get(key)
        if exp is not None and exp <= self.clock():
            self._data.pop(key, None)
            self._expires.pop(key, None)
        return key in self._data

    def _list(self, key: str, create: bool = False) -> list[str]:
        if self._alive(key):
            value = self._data[key]
            if not isinstance(value, list):
                raise TypeError(f"WRONGTYPE {key} is not a list")
            return value
        if create:
            self._data[key] = []
            return self._data[key]
        return []

    def _drop_empty(self, key: str) -> None:
        if key in self._data and isinstance(self._data[key], (list, set)) and not self._data[key]:
            self._data.pop(key, None)
            self._expires.pop(key, None)

    def keys_alive(self) -> list[str]:
        with self._lock:
            return sorted(k for k in list(self._data) if self._alive(k))

    # -- connection -------------------------------------------------------------------------------
    def ping(self) -> bool:
        self.calls.append("ping")
        return True

    # -- strings and keys -----------------------------------------------------------------------
    def set(self, name: str, value: Any, ex: float | None = None, px: float | None = None, nx: bool = False, xx: bool = False) -> bool | None:
        self.calls.append("set")
        with self._lock:
            exists = self._alive(name)
            if (nx and exists) or (xx and not exists):
                return None
            self._data[name] = str(value)
            self._expires.pop(name, None)
            if ex is not None:
                self._expires[name] = self.clock() + _seconds(ex, "ex", 1)
            elif px is not None:
                self._expires[name] = self.clock() + _seconds(px, "px", 1000)
            return True

    def get(self, name: str) -> str | None:
        self.calls.append("get")
        with self._lock:
            if not self._alive(name):
                return None
            value = self._data[name]
            if not isinstance(value, str):
                raise TypeError(f"WRONGTYPE {name} is not a string")
            return value

    def delete(self, *names: str) -> int:
        self.calls.append("delete")
        with self._lock:
            n = 0
            for name in names:
                if self._alive(name):
                    n += 1
                self._data.pop(name, None)
                self._expires.pop(name, None)
            return n

    def exists(self, *names: str) -> int:
        self.calls.append("exists")
        with self._lock:
            return sum(1 for name in names if self._alive(name))

    def expire(self, name: str, time: Any) -> bool:  # noqa: A002 - redis-py's parameter name
        self.calls.append("expire")
        if isinstance(time, datetime.timedelta):
            time = int(time.total_seconds())
        if isinstance(time, bool) or not isinstance(time, int):
            raise ResponseError("value is not an integer or out of range")  # the server's answer to EXPIRE k 61.0
        with self._lock:
            if not self._alive(name):
                return False
            self._expires[name] = self.clock() + float(time)
            return True

    def ttl(self, name: str) -> int:
        self.calls.append("ttl")
        with self._lock:
            if not self._alive(name):
                return -2
            exp = self._expires.get(name)
            return -1 if exp is None else int(round(exp - self.clock()))

    # -- lists ------------------------------------------------------------------------------------
    def lpush(self, name: str, *values: Any) -> int:
        self.calls.append("lpush")
        with self._lock:
            lst = self._list(name, create=True)
            for v in values:
                lst.insert(0, str(v))
            return len(lst)

    def rpush(self, name: str, *values: Any) -> int:
        self.calls.append("rpush")
        with self._lock:
            lst = self._list(name, create=True)
            lst.extend(str(v) for v in values)
            return len(lst)

    def llen(self, name: str) -> int:
        self.calls.append("llen")
        with self._lock:
            return len(self._list(name))

    def lrange(self, name: str, start: int, end: int) -> list[str]:
        self.calls.append("lrange")
        with self._lock:
            lst = self._list(name)
            stop = len(lst) if end == -1 else end + 1
            return list(lst[start:stop])

    def lrem(self, name: str, count: int, value: Any) -> int:
        self.calls.append("lrem")
        with self._lock:
            lst = self._list(name)
            removed = 0
            i = 0
            while i < len(lst) and (count == 0 or removed < abs(count)):
                if lst[i] == str(value):
                    del lst[i]
                    removed += 1
                else:
                    i += 1
            self._drop_empty(name)
            return removed

    def lmove(self, first_list: str, second_list: str, src: str = "LEFT", dest: str = "RIGHT") -> str | None:
        """Atomically pop from one end of ``first_list`` and push onto one end of ``second_list``."""
        self.calls.append("lmove")
        with self._lock:
            lst = self._list(first_list)
            if not lst:
                return None
            item = lst.pop(0) if src.upper() == "LEFT" else lst.pop()
            self._drop_empty(first_list)
            target = self._list(second_list, create=True)
            if dest.upper() == "LEFT":
                target.insert(0, item)
            else:
                target.append(item)
            return item

    def brpop(self, keys: list[str], timeout: float = 0) -> tuple[str, str] | None:
        """The old, unacknowledged take (kept so a test can show what it lost)."""
        self.calls.append("brpop")
        with self._lock:
            for key in keys:
                lst = self._list(key)
                if lst:
                    item = lst.pop()
                    self._drop_empty(key)
                    return key, item
        return None

    # -- sets -------------------------------------------------------------------------------------
    def sadd(self, name: str, *values: Any) -> int:
        self.calls.append("sadd")
        with self._lock:
            if not self._alive(name):
                self._data[name] = set()
            s = self._data[name]
            before = len(s)
            s.update(str(v) for v in values)
            return len(s) - before

    def srem(self, name: str, *values: Any) -> int:
        self.calls.append("srem")
        with self._lock:
            if not self._alive(name):
                return 0
            s = self._data[name]
            before = len(s)
            s.difference_update(str(v) for v in values)
            self._drop_empty(name)
            return before - len(s)

    def smembers(self, name: str) -> set[str]:
        self.calls.append("smembers")
        with self._lock:
            return set(self._data[name]) if self._alive(name) else set()

    # -- streams (live run events) ---------------------------------------------------------------
    def xadd(self, name: str, fields: dict[str, Any], maxlen: int | None = None, approximate: bool = True) -> str:
        self.calls.append("xadd")
        with self._lock:
            self._seq += 1
            entry_id = f"{int(self.clock() * 1000)}-{self._seq}"
            stream = self._list(name, create=True)
            stream.append((entry_id, {k: str(v) for k, v in fields.items()}))  # type: ignore[arg-type]
            if maxlen is not None and len(stream) > maxlen:
                del stream[: len(stream) - maxlen]
            return entry_id

    def xread(self, streams: dict[str, str], count: int | None = None, block: int | None = None) -> list[Any]:
        self.calls.append("xread")
        out = []
        with self._lock:
            for name, last in streams.items():
                entries = self._list(name)
                seq = int(str(last).split("-")[1]) if "-" in str(last) else 0
                got = [(eid, f) for eid, f in entries if int(eid.split("-")[1]) > seq]  # type: ignore[misc]
                if count is not None:
                    got = got[:count]
                if got:
                    out.append((name, got))
        return out
