"""Git: export the open workflow into a repository folder and drive the person's own ``git`` program.

Threat model: every input (repository name, ref, message, remote URL, workflow content) is hostile. Rules:
- ``git`` is run with an argument list (never a shell), fixed timeouts and capped output, in a scrubbed environment
  (no inherited ``GIT_*`` variables), with hooks pointed at an empty folder, fsmonitor off and symlinks off.
- Repositories live only under ``<extension data>/repos/<name>``; a name is a plain word, so ``..``, absolute paths,
  separators and links are refused, and every write is checked to stay inside the repository.
- A ref is checked with ``git check-ref-format`` and a conservative character set; a leading ``-`` is refused.
- A remote is ``https://`` or ``ssh`` only, with no credentials in it. Local paths are refused in production; only
  Python callers can enable them (the keyword ``allow_local_under`` of ``remote_set`` / ``push``), which no payload,
  setting or environment variable reaches. The tests use it for a bare repository in a temporary folder.
- Nothing reads, stores or logs a token; URLs shown to the person have credentials removed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

OUT_CAP = 200_000
TIMEOUT = 30
PUSH_TIMEOUT = 120
LOG_MAX = 100
MESSAGE_MAX = 5000
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
#: Windows device names (CON, NUL, COM1.txt ...): creating a folder called that fails or reaches a device.
WINDOWS_RESERVED = re.compile(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", re.I)
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
HOST_RE = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9.-]{0,252}|\[[0-9A-Fa-f:.]{2,45}\])$")
PATH_RE = re.compile(r"^[A-Za-z0-9._~/%+@-]+$")
USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
KEEP_ENV = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA",
            "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "HOMEDRIVE", "HOMEPATH", "SSH_AUTH_SOCK", "XDG_CONFIG_HOME", "USERNAME", "USER")


class GitError(ValueError):
    """A refusal or a git failure, worded for the person."""


# --- helpers ---------------------------------------------------------------------------------------------------------

def _need(ctx: Any, perm: str) -> None:
    if perm not in getattr(ctx, "granted", set()):
        raise PermissionError(f"this needs the permission {perm!r}, which this extension was not granted")


def _git_exe() -> str:
    exe = shutil.which("git")
    if not exe:
        raise GitError("Git is not installed (or not on PATH). Install it from https://git-scm.com/downloads, restart Qaulium Studio and try again.")
    return exe


def strip_credentials(text: str) -> str:
    """Remove user:password@ (and a bare token@) from every URL in ``text``; an ssh user name without a password stays."""
    text = re.sub(r"((?:https?|ftp)://)[^/@\s]*@", r"\1", text, flags=re.I)
    return re.sub(r"(ssh://[^/@\s:]*):[^/@\s]*@", r"\1@", text, flags=re.I)


def _clean(text: str, limit: int = OUT_CAP) -> str:
    text = strip_credentials(text.replace("\r\n", "\n"))
    return text if len(text) <= limit else text[:limit] + "\n... (output cut)"


def _env(data: Path, *, push: bool = False) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in KEEP_ENV}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_PAGER="cat", GIT_EDITOR="true", GIT_OPTIONAL_LOCKS="0", LC_ALL="C",
               GIT_SSH_COMMAND="ssh -o BatchMode=yes", GIT_CEILING_DIRECTORIES=str(data), GIT_ASKPASS="", SSH_ASKPASS="")
    if not push:  # push keeps the system config so a system-wide credential helper (Git Credential Manager on Windows) still works
        env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def _hooks_dir(data: Path) -> Path:
    d = Path(data) / "empty-hooks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def run_git(data: Path, repo: Path | None, args: list[str], *, stdin: str | None = None, timeout: int = TIMEOUT, push: bool = False,
            extra_config: tuple[str, ...] = ()) -> tuple[int, str, str]:
    """Run ``git`` with the hardened base options. Returns (exit code, stdout, stderr), each capped."""
    cmd = [_git_exe(), "--no-pager", "-c", f"core.hooksPath={_hooks_dir(data).as_posix()}", "-c", "core.fsmonitor=false", "-c", "core.symlinks=false",
           "-c", "core.protectNTFS=true", "-c", "commit.gpgsign=false", "-c", "user.useConfigOnly=true"]
    for kv in extra_config:
        cmd += ["-c", kv]
    cmd += args
    proc = subprocess.Popen(cmd, cwd=str(repo) if repo else str(data), env=_env(Path(data), push=push), shell=False,  # noqa: S603
                            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    bufs: list[bytearray] = [bytearray(), bytearray()]
    over = threading.Event()

    def pump(stream: Any, buf: bytearray) -> None:
        while True:
            chunk = stream.read(8192)
            if not chunk:
                return
            if len(buf) < OUT_CAP:
                buf += chunk[: OUT_CAP - len(buf)]
            else:
                over.set()
                proc.kill()
                return

    threads = [threading.Thread(target=pump, args=(proc.stdout, bufs[0]), daemon=True), threading.Thread(target=pump, args=(proc.stderr, bufs[1]), daemon=True)]
    for t in threads:
        t.start()
    if stdin is not None:
        try:
            proc.stdin.write(stdin.encode("utf-8"))  # type: ignore[union-attr]
            proc.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise GitError(f"git took longer than {timeout} s and was stopped (a remote that waits for a password never answers: set up git credentials first)") from None
    for t in threads:
        t.join(2)
    out, err = bufs[0].decode("utf-8", "replace"), bufs[1].decode("utf-8", "replace")
    if over.is_set():
        out += "\n... (output cut)"
    return proc.returncode, out, err


def _ok(data: Path, repo: Path | None, args: list[str], **kw: Any) -> str:
    rc, out, err = run_git(data, repo, args, **kw)
    if rc != 0:
        raise GitError(_clean((err or out).strip() or f"git exited with status {rc}", 2000))
    return out


# --- validation ------------------------------------------------------------------------------------------------------

def repos_root(data: Path) -> Path:
    return Path(data) / "repos"


def _is_link(p: Path) -> bool:
    return p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())


def repo_path(data: Path, name: Any, *, must_exist: bool = True) -> Path:
    """The repository folder for ``name``, proven to be a real folder directly inside ``<data>/repos``."""
    name = "workflows" if name in (None, "") else name
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or ".." in name or name.endswith(".") or WINDOWS_RESERVED.fullmatch(name):
        raise GitError("the repository folder name may only hold letters, digits, '.', '_' and '-' (no paths, no '..')")
    base = repos_root(data)
    base.mkdir(parents=True, exist_ok=True)
    p = base / name
    if _is_link(p):
        raise GitError("that repository folder is a link; links are not followed")
    if p.exists() and p.resolve().parent != base.resolve():
        raise GitError("that repository folder is outside the extension's repositories folder")
    if must_exist and not (p / ".git").is_dir():
        raise GitError(f"there is no repository called {name!r} yet: run 'Initialise a repository folder' first")
    return p


def valid_ref(data: Path, name: Any) -> str:
    """A branch name git accepts, with no leading '-' and only conservative characters."""
    if (not isinstance(name, str) or not name or name.startswith("-") or not REF_RE.fullmatch(name) or ".." in name
            or name.endswith((".lock", "/", ".")) or "@{" in name):
        raise GitError(f"{str(name)[:60]!r} is not an acceptable branch name (letters, digits, '.', '_', '-' and '/'; no leading '-')")
    rc, _, _ = run_git(data, None, ["check-ref-format", f"refs/heads/{name}"])
    if rc != 0:
        raise GitError(f"git rejects {name!r} as a branch name")
    return name


def validate_remote(url: Any, *, allow_local_under: Path | None = None) -> tuple[str, bool]:
    """Return (url, is_local). Only https, ssh (ssh:// or user@host:path) and, for Python callers only, a local path."""
    if not isinstance(url, str) or not url.strip() or len(url) > 500:
        raise GitError("give the remote's URL (https://host/owner/repo.git or git@host:owner/repo.git)")
    u = url.strip()
    if any(ord(c) < 33 or ord(c) == 127 for c in u):
        raise GitError("a remote URL cannot contain spaces or control characters")
    if u.startswith("-"):
        raise GitError("a remote URL cannot start with '-'")
    if "::" in u or u.lower().startswith(("ext:", "fd:", "file:", "git:", "http:", "ftp:", "ftps:")):
        raise GitError("this transport is not allowed: use an https:// or ssh remote")
    m = re.fullmatch(r"(https|ssh)://(?:([^/@]*)@)?([^/@:]+|\[[^\]]+\])(?::(\d{1,5}))?(/[^?#]*)?", u, flags=re.I)
    if m:
        scheme, userinfo, host, _port, path = m.groups()
        if _port is not None and not 1 <= int(_port) <= 65535:
            raise GitError("that remote URL has a port outside 1 to 65535")
        if scheme.lower() == "https" and userinfo is not None:
            raise GitError("do not put a user name, password or token in the URL; use a git credential helper")
        if userinfo is not None and (":" in userinfo or not USER_RE.fullmatch(userinfo)):
            raise GitError("an ssh URL may name a user but must not hold a password")
        if not HOST_RE.fullmatch(host) or not path or not PATH_RE.fullmatch(path) or ".." in path.split("/"):
            raise GitError("that remote URL is not acceptable")
        return u, False
    m = re.fullmatch(r"([A-Za-z0-9._-]{1,64})@([^/:@]+):([^:@]+)", u)  # scp-like: git@host:owner/repo.git
    if m and HOST_RE.fullmatch(m.group(2)) and not m.group(3).startswith("-") and PATH_RE.fullmatch(m.group(3)) and ".." not in m.group(3).split("/"):
        return u, False
    if allow_local_under is not None and Path(u).is_absolute():
        p = Path(u).resolve()
        if p.is_relative_to(Path(allow_local_under).resolve()):
            return str(p), True
        raise GitError("a local remote is only allowed inside the folder the caller named")
    raise GitError("only https:// and ssh remotes are allowed (not local paths, file://, ext:: or other transports)")


def _message(message: Any) -> str:
    if not isinstance(message, str) or not message.strip():
        raise GitError("write a commit message")
    if len(message) > MESSAGE_MAX or "\x00" in message:
        raise GitError(f"the commit message must be at most {MESSAGE_MAX} characters, with no NUL character")
    return message.strip() + "\n"


def _slug(text: Any, limit: int, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:limit].strip("-")
    return s or fallback


# --- report pieces (plain dicts the shared view draws) -----------------------------------------------------------------

def _kv(title: str, items: list[tuple[str, Any]]) -> dict[str, Any]:
    return {"kind": "kv", "title": title, "items": [[k, v] for k, v in items]}


def _code(title: str, body: str) -> dict[str, Any]:
    return {"kind": "code", "title": title, "text": body}


def _report(title: str, sections: list[dict[str, Any]], notes: list[str] | None = None, **data: Any) -> dict[str, Any]:
    return {"title": title, "summary": "", "notes": notes or [], "sections": sections, "data": data}


def _p(payload: Any, key: str, default: Any = None) -> Any:
    v = (payload or {}).get(key)
    return default if v in (None, "") else v


def _current(data: Path, repo: Path) -> str | None:
    rc, out, _ = run_git(data, repo, ["symbolic-ref", "--short", "-q", "HEAD"])
    return out.strip() if rc == 0 and out.strip() else None


def _state(data: Path, repo: Path) -> list[dict[str, Any]]:
    status = _ok(data, repo, ["status", "--short", "--untracked-files=all"])
    stat = _ok(data, repo, ["diff", "--cached", "--stat", "--no-color"])
    return [_code("git status --short", _clean(status) or "(clean)"), _code("git diff --cached --stat", _clean(stat) or "(nothing staged)")]


# --- core operations (callable with a plain data folder; the tests call these) -----------------------------------------

def repo_init(data: Path, name: Any) -> dict[str, Any]:
    p = repo_path(data, name, must_exist=False)
    p.mkdir(parents=True, exist_ok=True)
    if not (p / ".git").is_dir():
        _ok(data, p, ["init", "--quiet"])
        _ok(data, p, ["symbolic-ref", "HEAD", "refs/heads/main"])
    return _report("Repository ready", [_kv("Repository", [("name", p.name), ("folder", str(p)), ("branch", _current(data, p)), ("git", _ok(data, None, ["--version"]).strip())])])


def workflow_document(workflow: dict[str, Any]) -> tuple[str, str]:
    """(file name, text): stable JSON, sorted keys, 2-space indent, trailing newline; the same workflow gives the same bytes."""
    doc = {"format": "qaulium-workflow-export/v1", "id": str(workflow.get("id") or ""), "name": str(workflow.get("name") or ""), "graph": workflow.get("graph")}
    text = json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    return f"{_slug(doc['name'], 40, 'workflow')}-{_slug(doc['id'], 16, 'id')}.json", text


def export_workflow(data: Path, name: Any, workflow: Any) -> dict[str, Any]:
    if not isinstance(workflow, dict) or workflow.get("graph") is None:
        raise GitError("open a workflow first: there is nothing to export")
    p = repo_path(data, name)
    fname, text = workflow_document(workflow)
    folder = p / "workflows"
    if _is_link(folder):
        raise GitError("the repository's 'workflows' folder is a link; refusing to write through it")
    folder.mkdir(exist_ok=True)
    if folder.resolve().parent != p.resolve():
        raise GitError("the repository's 'workflows' folder resolves outside the repository")
    target = folder / fname
    if target.is_symlink():
        raise GitError("the target file is a link; refusing to write through it")
    tmp = folder / (fname + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, target)  # replaces a link itself, never follows it
    _ok(data, p, ["add", "--", f"workflows/{fname}"])
    return _report("Workflow exported", [_kv("File", [("path", f"workflows/{fname}"), ("bytes", len(text.encode()))]), *_state(data, p)], file=f"workflows/{fname}")


def _identity(data: Path, p: Path) -> tuple[str, str]:
    rc1, name, _ = run_git(data, p, ["config", "--get", "user.name"])
    rc2, email, _ = run_git(data, p, ["config", "--get", "user.email"])
    if rc1 != 0 or rc2 != 0 or not name.strip() or not email.strip():
        raise GitError("git does not know who you are. Run these once in a terminal, with your own details, then commit again:\n"
                       "  git config --global user.name \"Your Name\"\n  git config --global user.email \"you@example.com\"")
    return name.strip(), email.strip()


def commit(data: Path, name: Any, message: Any) -> dict[str, Any]:
    msg = _message(message)
    p = repo_path(data, name)
    who = _identity(data, p)
    _ok(data, p, ["add", "-A", "--", "workflows"])
    if not _ok(data, p, ["diff", "--cached", "--name-only"]).strip():
        raise GitError("nothing to commit: export a changed workflow first")
    _ok(data, p, ["commit", "--no-verify", "--no-gpg-sign", "-F", "-"], stdin=msg)
    head = _ok(data, p, ["log", "-1", "--format=%h %s"]).strip()
    return _report("Committed", [_kv("Commit", [("commit", _clean(head, 300)), ("author", f"{who[0]} <{who[1]}>")]), *_state(data, p)])


def log(data: Path, name: Any, limit: Any = 20) -> dict[str, Any]:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        raise GitError("the number of log lines must be a whole number") from None
    n = max(1, min(n, LOG_MAX))
    p = repo_path(data, name)
    rc, out, err = run_git(data, p, ["log", f"-n{n}", "--no-color", "--format=%h%x1f%an%x1f%aI%x1f%s"])
    rows: list[list[str]] = []
    if rc == 0:
        rows = [(_clean(line, 400).split("\x1f") + ["", "", "", ""])[:4] for line in out.splitlines() if line]
    elif "does not have any commits" not in err:
        raise GitError(_clean(err.strip(), 2000))
    return _report(f"Log (last {n} at most)", [{"kind": "table", "title": "Commits", "columns": ["commit", "author", "date", "message"], "rows": rows}],
                   notes=[] if rows else ["no commits yet"], commits=rows)


def branches(data: Path, name: Any) -> dict[str, Any]:
    p = repo_path(data, name)
    cur = _current(data, p)
    out = _ok(data, p, ["branch", "--list", "--format=%(refname:short)"])
    names = sorted(line.strip() for line in out.splitlines() if line.strip())
    if cur and cur not in names:
        names.append(cur)
    return _report("Branches", [_kv("Branches", [("current", cur), ("all", ", ".join(names) or "none yet")])], current=cur, branches=names)


def branch_create(data: Path, name: Any, branch: Any) -> dict[str, Any]:
    b = valid_ref(data, branch)
    p = repo_path(data, name)
    _ok(data, p, ["switch", "-c", b])
    return branches(data, name)


def branch_switch(data: Path, name: Any, branch: Any) -> dict[str, Any]:
    b = valid_ref(data, branch)
    p = repo_path(data, name)
    rc, _, _ = run_git(data, p, ["show-ref", "--verify", "--quiet", f"refs/heads/{b}"])
    if rc != 0:
        raise GitError(f"there is no branch called {b!r}")
    _ok(data, p, ["switch", "--no-guess", b])
    return branches(data, name)


def remote_set(data: Path, name: Any, url: Any, *, allow_local_under: Path | None = None) -> dict[str, Any]:
    u, _local = validate_remote(url, allow_local_under=allow_local_under)
    p = repo_path(data, name)
    rc, _, _ = run_git(data, p, ["config", "--get", "remote.origin.url"])
    _ok(data, p, ["remote", "set-url" if rc == 0 else "add", "origin", u])
    return _report("Remote set", [_kv("Remote", [("origin", strip_credentials(u))])])


def push(data: Path, name: Any, *, granted: set[str], allow_local_under: Path | None = None) -> dict[str, Any]:
    if "network" not in granted:
        raise PermissionError("pushing needs the permission 'network', which this extension was not granted")
    p = repo_path(data, name)
    rc, url, _ = run_git(data, p, ["config", "--get", "remote.origin.url"])
    if rc != 0 or not url.strip():
        raise GitError("no remote is set: use 'Set the remote' first")
    u, local = validate_remote(url.strip(), allow_local_under=allow_local_under)  # re-checked: the stored value is not trusted
    cur = _current(data, p)
    if not cur:
        raise GitError("there is no current branch to push")
    b = valid_ref(data, cur)
    allow = ["protocol.allow=never", "protocol.https.allow=always", "protocol.ssh.allow=always"] + (["protocol.file.allow=always"] if local else [])
    rc, out, err = run_git(data, p, ["push", "--porcelain", "--no-verify", "--", u, f"refs/heads/{b}:refs/heads/{b}"], timeout=PUSH_TIMEOUT, push=True, extra_config=tuple(allow))
    text = _clean((out + "\n" + err).strip(), 4000)
    if rc != 0:
        raise GitError(f"push failed (nothing was changed on your side):\n{text}\n"
                       "Push uses your own git credentials (credential helper or SSH agent). Signing in with GitHub in Studio does not provide them.")
    return _report("Pushed", [_kv("Push", [("remote", strip_credentials(u)), ("branch", b)]), _code("git push", text)])


# --- commands (called by the extension host as function(ctx, payload)) -------------------------------------------------

def init(ctx: Any, payload: Any) -> dict[str, Any]:
    _need(ctx, "project.files.write")
    return repo_init(ctx.data, _p(payload, "repo"))


def export(ctx: Any, payload: Any) -> dict[str, Any]:
    _need(ctx, "workflow.read")
    _need(ctx, "project.files.write")
    return export_workflow(ctx.data, _p(payload, "repo"), (payload or {}).get("workflow"))


def commit_cmd(ctx: Any, payload: Any) -> dict[str, Any]:
    _need(ctx, "project.files.write")
    return commit(ctx.data, _p(payload, "repo"), (payload or {}).get("message"))


def log_cmd(ctx: Any, payload: Any) -> dict[str, Any]:
    return log(ctx.data, _p(payload, "repo"), _p(payload, "limit", 20))


def branches_cmd(ctx: Any, payload: Any) -> dict[str, Any]:
    return branches(ctx.data, _p(payload, "repo"))


def branch_create_cmd(ctx: Any, payload: Any) -> dict[str, Any]:
    _need(ctx, "project.files.write")
    return branch_create(ctx.data, _p(payload, "repo"), (payload or {}).get("branch"))


def branch_switch_cmd(ctx: Any, payload: Any) -> dict[str, Any]:
    _need(ctx, "project.files.write")
    return branch_switch(ctx.data, _p(payload, "repo"), (payload or {}).get("branch"))


def remote_cmd(ctx: Any, payload: Any) -> dict[str, Any]:
    _need(ctx, "project.files.write")
    return remote_set(ctx.data, _p(payload, "repo"), (payload or {}).get("url"))


def push_cmd(ctx: Any, payload: Any) -> dict[str, Any]:
    return push(ctx.data, _p(payload, "repo"), granted=set(getattr(ctx, "granted", set())))
