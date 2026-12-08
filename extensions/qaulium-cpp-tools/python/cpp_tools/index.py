"""The workspace symbol index: walk the folder, index each C/C++ file once, refresh only what changed.

A file is re-indexed only when its modification time (ns) or size differs from the cached record. The
records are kept in memory for the life of the service process and also saved under the extension's data
folder, so the next start is incremental too."""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

from . import decls

EXTS = {".c", ".h", ".cc", ".cpp", ".cxx", ".c++", ".hh", ".hpp", ".hxx", ".h++", ".inl", ".ipp", ".tpp", ".ixx", ".cppm"}
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".idea", ".vscode", "CMakeFiles", ".cache", "target", "build", "out", "dist"}
MAX_FILES = 20000
MAX_FILE_BYTES = 2 * 1024 * 1024
CACHE_VERSION = 2

_memory: dict[str, "Index"] = {}


def read_text(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES:
        return None
    return raw.decode("utf-8", "replace")


class Index:
    def __init__(self, workspace: str, cache_dir: str | None = None) -> None:
        self.workspace = os.path.abspath(workspace)
        self.files: dict[str, dict[str, Any]] = {}  # rel path (posix) -> {mtime, size, symbols, includes}
        self.by_name: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        self.cache_path = os.path.join(cache_dir, "index-" + hashlib.sha1(self.workspace.encode("utf-8", "replace")).hexdigest()[:16] + ".json") if cache_dir else None
        self.stats: dict[str, Any] = {}
        self._loaded = False

    # -- persistence ---------------------------------------------------------------------------------------

    def _load(self) -> None:
        if self._loaded or not self.cache_path:
            self._loaded = True
            return
        self._loaded = True
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                doc = json.load(f)
            if doc.get("version") == CACHE_VERSION and doc.get("workspace") == self.workspace:
                self.files = doc["files"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError) as exc:
            self.stats["cacheWarning"] = f"ignored an unreadable index cache ({type(exc).__name__}: {exc}); rebuilding"

    def _save(self) -> None:
        if not self.cache_path:
            return
        try:
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": CACHE_VERSION, "workspace": self.workspace, "files": self.files}, f, separators=(",", ":"))
            os.replace(tmp, self.cache_path)
        except OSError as exc:
            self.stats["cacheWarning"] = f"could not save the index cache: {exc}"

    # -- refresh -------------------------------------------------------------------------------------------

    def walk(self) -> tuple[list[str], bool]:
        out: list[str] = []
        truncated = False
        for root, dirs, names in os.walk(self.workspace):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("cmake-build"))
            for n in sorted(names):
                if os.path.splitext(n)[1].lower() in EXTS:
                    out.append(os.path.join(root, n))
                    if len(out) >= MAX_FILES:
                        return out, True
        return out, truncated

    def refresh(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        self._load()
        paths, truncated = self.walk()
        seen: set[str] = set()
        reindexed = skipped = 0
        errors: list[dict[str, str]] = []
        for p in paths:
            rel = os.path.relpath(p, self.workspace).replace(os.sep, "/")
            seen.add(rel)
            try:
                st = os.stat(p)
            except OSError as exc:
                errors.append({"path": rel, "error": str(exc)})
                continue
            rec = self.files.get(rel)
            if rec and rec["mtime"] == st.st_mtime_ns and rec["size"] == st.st_size:
                continue
            if st.st_size > MAX_FILE_BYTES:
                skipped += 1
                self.files[rel] = {"mtime": st.st_mtime_ns, "size": st.st_size, "symbols": [], "includes": [], "skipped": "larger than 2 MB"}
                continue
            text = read_text(p)
            if text is None:
                errors.append({"path": rel, "error": "cannot read"})
                continue
            r = decls.index_text(text)
            if r.get("error"):
                errors.append({"path": rel, "error": r["error"]})
            self.files[rel] = {"mtime": st.st_mtime_ns, "size": st.st_size, "symbols": r["symbols"], "includes": r["includes"]}
            reindexed += 1
        removed = [r for r in self.files if r not in seen]
        for r in removed:
            del self.files[r]
        if reindexed or removed:
            self._save()
        self.by_name = {}
        for rel, rec in self.files.items():
            for s in rec["symbols"]:
                self.by_name.setdefault(s["name"], []).append((rel, s))
        self.stats.update(files=len(self.files), reindexed=reindexed, removed=len(removed), skippedLarge=skipped, truncated=truncated, errors=errors[:20], errorCount=len(errors),
                          symbols=sum(len(r["symbols"]) for r in self.files.values()), ms=round((time.perf_counter() - t0) * 1000, 1))
        return dict(self.stats)

    def abspath(self, rel: str) -> str:
        return os.path.normpath(os.path.join(self.workspace, rel))

    def all_symbols(self):
        for rel, rec in self.files.items():
            for s in rec["symbols"]:
                yield rel, s


def get(workspace: str, cache_dir: str | None) -> Index:
    key = os.path.abspath(workspace)
    idx = _memory.get(key)
    if idx is None:
        idx = _memory[key] = Index(workspace, cache_dir)
    return idx
