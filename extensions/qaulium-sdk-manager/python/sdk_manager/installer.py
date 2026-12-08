"""The install planner and the (grant-gated) installer, uninstall of what this extension installed, the
global.json reader/writer and the PATH instructions.

The only installer used is Microsoft's published ``dotnet-install`` script (https://dot.net/v1/). It is
always pointed at a per-user directory under this extension's own data folder, with ``-NoPath`` /
``--no-path`` so nothing system-wide or in the user's environment is changed, and it is never run elevated."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import dotnet, proc, versions

PS1_URL = "https://dot.net/v1/dotnet-install.ps1"
SH_URL = "https://dot.net/v1/dotnet-install.sh"
ALLOWED_HOSTS = ("dot.net", "builds.dotnet.microsoft.com", "dotnetcli.azureedge.net", "dotnetcli.blob.core.windows.net")
MAX_SCRIPT_BYTES = 2 * 1024 * 1024
_CHANNEL = re.compile(r"^(?:LTS|STS|\d{1,2}\.\d{1,2}(?:\.\dxx)?)$")
_VERSION = re.compile(r"^(?:latest|\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]{1,40})?)$")
QUALITIES = ("daily", "preview", "GA")
RUNTIMES = {"dotnet": "Microsoft.NETCore.App", "aspnetcore": "Microsoft.AspNetCore.App", "windowsdesktop": "Microsoft.WindowsDesktop.App"}
ARCHES = ("x64", "x86", "arm64", "arm", "s390x", "ppc64le", "loongarch64", "riscv64")
WRITE_FILES = "project.files.write"


class Refused(PermissionError):
    """An action refused because the extension was not granted what it needs; the message says how to fix it."""


# ---------------------------------------------------------------------------------------------- planner


def plan_install(request: dict[str, Any], *, install_dir: str, platform: str | None = None) -> dict[str, Any]:
    """The exact ``dotnet-install`` invocation for ``request``. Nothing is run or downloaded.

    request keys: ``kind`` ("sdk" default, or "runtime"), ``runtime`` ("dotnet" default, "aspnetcore",
    "windowsdesktop"; runtimes only), one of ``version`` (``8.0.100``, ``latest``) or ``channel`` (``8.0``,
    ``8.0.1xx``, ``LTS``, ``STS``; default LTS), ``quality`` (daily, preview, GA; channel only),
    ``architecture``."""
    if not isinstance(request, dict):
        raise ValueError("the request must be an object")
    platform = platform or ("windows" if sys.platform == "win32" else "posix")
    if platform not in ("windows", "posix"):
        raise ValueError("platform must be 'windows' or 'posix'")
    unknown = sorted(set(request) - {"kind", "runtime", "version", "channel", "quality", "architecture", "workspace", "expectedSha256", "timeout", "dryRun"})
    if unknown:
        raise ValueError(f"unknown request field(s): {', '.join(unknown)}")
    kind = request.get("kind", "sdk")
    if kind not in ("sdk", "runtime"):
        raise ValueError("kind must be 'sdk' or 'runtime'")
    version, channel = request.get("version"), request.get("channel")
    if version is not None and channel is not None:
        raise ValueError("give either version or channel, not both: dotnet-install takes one of them")
    if version is not None and (not isinstance(version, str) or not _VERSION.match(version)):
        raise ValueError(f"version {version!r} must be 'latest' or like 8.0.100 or 9.0.100-preview.1.24101.2")
    if channel is None and version is None:
        channel = "LTS"
    if channel is not None and (not isinstance(channel, str) or not _CHANNEL.match(channel)):
        raise ValueError(f"channel {channel!r} must be LTS, STS, or like 8.0 or 8.0.1xx")
    quality = request.get("quality")
    if quality is not None:
        if quality not in QUALITIES:
            raise ValueError(f"quality must be one of {', '.join(QUALITIES)}")
        if version is not None:
            raise ValueError("quality applies to a channel, not to an exact version")
    arch = request.get("architecture")
    if arch is not None and arch not in ARCHES:
        raise ValueError(f"architecture must be one of {', '.join(ARCHES)}")
    runtime = request.get("runtime")
    if kind == "sdk" and runtime is not None:
        raise ValueError("runtime applies only to kind 'runtime'")
    if kind == "runtime":
        runtime = runtime or "dotnet"
        if runtime not in RUNTIMES:
            raise ValueError(f"runtime must be one of {', '.join(RUNTIMES)}")
        if runtime == "windowsdesktop" and platform != "windows":
            raise ValueError("the Windows Desktop runtime exists only on Windows")
    if not isinstance(install_dir, str) or not install_dir or "\x00" in install_dir:
        raise ValueError("install_dir must be a path")

    if platform == "windows":
        url, script = PS1_URL, "dotnet-install.ps1"
        args = ["-InstallDir", install_dir, "-NoPath"]
        if version is not None:
            args = ["-Version", version] + args
        else:
            args = ["-Channel", channel] + args
        if quality:
            args += ["-Quality", quality]
        if runtime:
            args += ["-Runtime", runtime]
        if arch:
            args += ["-Architecture", arch]
        prefix = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    else:
        url, script = SH_URL, "dotnet-install.sh"
        args = ["--install-dir", install_dir, "--no-path"]
        args = (["--version", version] if version is not None else ["--channel", channel]) + args
        if quality:
            args += ["--quality", quality]
        if runtime:
            args += ["--runtime", runtime]
        if arch:
            args += ["--architecture", arch]
        prefix = ["bash"]
    argv_tail = args

    def quote(a: str) -> str:
        return shlex.quote(a) if platform == "posix" else (f'"{a}"' if re.search(r"\s", a) else a)

    shown = " ".join(quote(a) for a in prefix + ["./" + script] + argv_tail)
    return {
        "kind": kind,
        "request": {k: v for k, v in {"version": version, "channel": channel, "quality": quality, "runtime": runtime, "architecture": arch}.items() if v is not None},
        "platform": platform,
        "scriptUrl": url,
        "scriptName": script,
        "installDir": install_dir,
        "argvPrefix": prefix,
        "argvTail": argv_tail,
        "command": shown,
        "steps": [
            {"id": "download", "description": f"download {url} (https only) and record its sha256", "url": url},
            {"id": "run", "description": "run the downloaded script with the arguments below, as the current user, without elevation", "argv": prefix + ["<downloaded script>"] + argv_tail},
        ],
        "notes": [
            "Installs side by side into the per-user directory above; nothing system-wide is changed and no administrator rights are used.",
            "-NoPath / --no-path: the script does not change PATH or DOTNET_ROOT; use the path-instructions command to use this install.",
            "The runtime(s) installed come with the SDK; a runtime-only install is for running apps.",
        ],
    }


# ---------------------------------------------------------------------------------------------- the installer

Downloader = Callable[[str], bytes]
Runner = Callable[[list[str], Callable[[str], None], float, dict[str, str]], dict[str, Any]]


def default_downloader(url: str) -> bytes:
    """Download over https from an allow-listed host only, with a size cap and a timeout."""
    from urllib.parse import urlparse

    u = urlparse(url)
    if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"refusing to download {url}: only https from {', '.join(ALLOWED_HOSTS)}")

    class _Guard(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
            p = urlparse(newurl)
            if p.scheme != "https" or p.hostname not in ALLOWED_HOSTS:
                raise urllib.error.URLError(f"refusing a redirect to {newurl}")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(_Guard)
    req = urllib.request.Request(url, headers={"User-Agent": "qaulium-sdk-manager"})
    with opener.open(req, timeout=60) as r:  # noqa: S310 - scheme and host checked above
        data = r.read(MAX_SCRIPT_BYTES + 1)
    if len(data) > MAX_SCRIPT_BYTES:
        raise ValueError("the installer script is larger than 2 MB; refusing it")
    return data


def default_runner(argv: list[str], on_line: Callable[[str], None], timeout: float, env: dict[str, str]) -> dict[str, Any]:
    """Run the installer, streaming each output line to ``on_line`` (progress). No shell."""
    import subprocess
    import threading

    if argv[0].lower().endswith((".bat", ".cmd")):
        raise proc.ToolError("batch-file", "refusing to run a batch file")
    merged = dict(os.environ)
    merged.update(env)
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=merged, shell=False, text=True, errors="replace", bufsize=1)
    tail: list[str] = []

    def pump() -> None:
        assert p.stdout is not None
        for line in p.stdout:
            line = line.rstrip()
            tail.append(line)
            del tail[:-40]
            on_line(line)

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    try:
        code = p.wait(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        p.kill()
        code, timed_out = None, True
    t.join(5)
    return {"exitCode": code, "timedOut": timed_out, "tail": tail[-20:]}


def _records_path(data: Path) -> Path:
    return data / "installs.json"


def read_records(data: Path) -> dict[str, Any]:
    try:
        return json.loads(_records_path(data).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"installs": [], "owned": {"sdks": [], "runtimes": []}}


def _write_json(path: Path, doc: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def install_dir_for(data: Path) -> str:
    return str(Path(data) / "dotnet")


def install(ctx: Any, request: dict[str, Any], *, runner: Runner | None = None, downloader: Downloader | None = None, platform: str | None = None) -> dict[str, Any]:
    """Download dotnet-install, log its sha256, run it into this extension's own directory. Needs the
    ``network`` permission: without it nothing is downloaded or run."""
    if "network" not in set(getattr(ctx, "granted", ())):
        raise Refused("installing .NET downloads the official dotnet-install script, which needs the 'network' permission. This extension was not granted it: grant it on the Extensions page (the install dialog lists it), or install .NET yourself with the plan from the plan-install command")
    data = Path(ctx.data)
    target = install_dir_for(data)
    plan = plan_install(request, install_dir=target, platform=platform)
    runner = runner or default_runner
    downloader = downloader or default_downloader
    ctx.log(f"planned: {plan['command']}")
    before = dotnet.scan_install_dir(target)
    body = downloader(plan["scriptUrl"])
    digest = hashlib.sha256(body).hexdigest()
    ctx.log(f"downloaded {plan['scriptUrl']} ({len(body)} bytes) sha256={digest}")
    expected = request.get("expectedSha256")
    if expected is not None and str(expected).lower() != digest:
        raise ValueError(f"the downloaded script's sha256 {digest} is not the expected {expected}; nothing was run")
    script = data / "scripts" / f"dotnet-install-{digest[:16]}{'.ps1' if plan['platform'] == 'windows' else '.sh'}"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_bytes(body)
    argv = plan["argvPrefix"] + [str(script)] + plan["argvTail"]
    os.makedirs(target, exist_ok=True)
    timeout = float(request.get("timeout", 1800))
    result = runner(argv, lambda line: ctx.log(line), timeout, {"DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"})
    after = dotnet.scan_install_dir(target)
    new_sdks = sorted(set(after["sdks"]) - set(before["sdks"]))
    new_rt = [r for r in after["runtimes"] if r not in before["runtimes"]]
    ok = result.get("exitCode") == 0
    rec = read_records(data)
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "request": plan["request"], "kind": plan["kind"], "scriptUrl": plan["scriptUrl"], "scriptSha256": digest, "argv": argv,
             "exitCode": result.get("exitCode"), "newSdks": new_sdks, "newRuntimes": new_rt}
    rec["installs"].append(entry)
    if ok:
        owned = rec.setdefault("owned", {"sdks": [], "runtimes": []})
        owned["sdks"] = sorted(set(owned["sdks"]) | set(new_sdks))
        owned["runtimes"] = owned["runtimes"] + [r for r in new_rt if r not in owned["runtimes"]]
    _write_json(_records_path(data), rec)
    out = {"ok": ok, "exitCode": result.get("exitCode"), "timedOut": bool(result.get("timedOut")), "scriptSha256": digest, "scriptPath": str(script), "argv": argv, "installDir": target,
           "newSdks": new_sdks, "newRuntimes": new_rt, "tail": result.get("tail", []), "plan": plan}
    if not ok:
        out["reason"] = "the installer timed out" if result.get("timedOut") else f"the installer exited with {result.get('exitCode')}; see the output tail"
    else:
        out["next"] = "Run the path-instructions command to use this install, or write a global.json with the use-sdk command."
    return out


def uninstall(ctx: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Remove one SDK or runtime version that THIS extension installed into its own directory."""
    kind = request.get("kind", "sdk")
    version = request.get("version")
    if kind not in ("sdk", "runtime") or not isinstance(version, str) or not versions.is_valid(version):
        raise ValueError("uninstall needs kind ('sdk' or 'runtime') and a valid version like 8.0.100")
    data = Path(ctx.data)
    root = Path(install_dir_for(data))
    rec = read_records(data)
    owned = rec.get("owned", {"sdks": [], "runtimes": []})
    if kind == "sdk":
        if version not in owned["sdks"]:
            raise ValueError(f"SDK {version} was not installed by this extension, so it is not removed. Remove system installs with the OS's own uninstaller; this extension only manages {root}")
        victim = root / "sdk" / version
    else:
        name = request.get("name", "Microsoft.NETCore.App")
        if name not in RUNTIMES.values():
            raise ValueError(f"name must be one of {', '.join(RUNTIMES.values())}")
        if {"name": name, "version": version} not in owned["runtimes"]:
            raise ValueError(f"{name} {version} was not installed by this extension, so it is not removed")
        victim = root / "shared" / name / version
    real = victim.resolve()
    if not str(real).startswith(str(root.resolve()) + os.sep) or victim.is_symlink():
        raise ValueError(f"{victim} is not inside this extension's own install directory; refusing")
    existed = victim.is_dir()
    if existed:
        shutil.rmtree(victim)
    if kind == "sdk":
        owned["sdks"] = [v for v in owned["sdks"] if v != version]
    else:
        owned["runtimes"] = [r for r in owned["runtimes"] if r != {"name": name, "version": version}]
    rec["owned"] = owned
    _write_json(_records_path(data), rec)
    return {"removed": existed, "kind": kind, "version": version, "path": str(victim), "remaining": dotnet.scan_install_dir(str(root)),
            "note": "" if existed else "the folder was already gone; the record was cleared"}


# ---------------------------------------------------------------------------------------------- global.json


def find_global_json(start: str) -> str | None:
    p = Path(start).resolve()
    for d in [p, *p.parents]:
        cand = d / "global.json"
        if cand.is_file():
            return str(cand)
    return None


def load_lenient(text: str) -> dict[str, Any]:
    """global.json may contain comments and trailing commas (the dotnet CLI allows both)."""
    try:
        doc = json.loads(text)
    except ValueError:
        cleaned = _strip_comments(text)
        cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
        doc = json.loads(cleaned)
    if not isinstance(doc, dict):
        raise ValueError("global.json must be a JSON object")
    return doc


def _strip_comments(text: str) -> str:
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def read_global_json(workspace: str, installed: list[str]) -> dict[str, Any]:
    path = find_global_json(workspace)
    if path is None:
        return {"found": False, "satisfied": True, "reason": "no global.json: the newest installed SDK is used", "installed": sorted(installed, key=lambda v: versions.parse(v) or versions.Ver(0, 0, 0), reverse=True)}
    try:
        doc = load_lenient(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {"found": True, "path": path, "satisfied": False, "error": f"cannot read {path}: {exc}", "reason": "global.json is not valid JSON; the dotnet CLI will refuse it too"}
    sdk = doc.get("sdk") or {}
    if not isinstance(sdk, dict):
        return {"found": True, "path": path, "satisfied": False, "error": "global.json 'sdk' must be an object"}
    pinned = sdk.get("version")
    out: dict[str, Any] = {"found": True, "path": path, "pinned": pinned, "rollForward": sdk.get("rollForward"), "allowPrerelease": sdk.get("allowPrerelease"), "installed": installed}
    if pinned is None:
        out.update(satisfied=bool(installed), selected=None, reason="global.json pins no SDK version; the newest installed SDK is used" if installed else "no SDK is installed")
        return out
    if not isinstance(pinned, str):
        out.update(satisfied=False, reason="sdk.version must be a string")
        return out
    res = versions.resolve_sdk(pinned, installed, sdk.get("rollForward"), sdk.get("allowPrerelease"))
    out.update(res)
    if not res["satisfied"]:
        want = versions.parse(pinned)
        out["fix"] = {"kind": "sdk", "version": pinned} if want else None
        out["fixPlan"] = f"install SDK {pinned}: use the plan-install command with {{\"version\": \"{pinned}\"}}"
    return out


def write_global_json(ctx: Any, workspace: str, version: str, roll_forward: str | None, allow_prerelease: bool | None, installed: list[str]) -> dict[str, Any]:
    if WRITE_FILES not in set(getattr(ctx, "granted", ())):
        raise Refused(f"writing global.json needs the '{WRITE_FILES}' permission, which this extension was not granted. Grant it on the Extensions page, or add the file yourself:\n" + json.dumps({"sdk": {"version": version}}, indent=2))
    if not versions.is_valid(version):
        raise ValueError(f"{version!r} is not an SDK version like 8.0.100")
    if roll_forward is not None and roll_forward not in versions.ROLL_FORWARD:
        raise ValueError(f"rollForward must be one of {', '.join(versions.ROLL_FORWARD)}")
    ws = Path(workspace)
    if not ws.is_dir():
        raise ValueError(f"workspace {workspace!r} is not a folder")
    path = ws / "global.json"
    doc: dict[str, Any] = {}
    previous = None
    if path.is_file():
        text = path.read_text(encoding="utf-8-sig")
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"{path} contains comments or trailing commas, which would be lost if it were rewritten. Edit sdk.version by hand ({exc})") from exc
        if not isinstance(doc, dict):
            raise ValueError(f"{path} is not a JSON object")
        previous = (doc.get("sdk") or {}).get("version") if isinstance(doc.get("sdk"), dict) else None
    sdk = doc.get("sdk") if isinstance(doc.get("sdk"), dict) else {}
    sdk["version"] = version
    if roll_forward is not None:
        sdk["rollForward"] = roll_forward
    elif "rollForward" not in sdk:
        sdk["rollForward"] = "latestPatch"
    if allow_prerelease is not None:
        sdk["allowPrerelease"] = bool(allow_prerelease)
    doc["sdk"] = sdk
    _write_json(path, doc)
    return {"path": str(path), "written": True, "previous": previous, "sdk": sdk, "installed": version in installed,
            "warning": None if version in installed else f"SDK {version} is not installed; builds will fail until it is (see plan-install)"}


# ---------------------------------------------------------------------------------------------- PATH instructions


def path_instructions(install_dir: str, platform: str | None = None) -> dict[str, Any]:
    """Text only: how to use the per-user install. Nothing is changed."""
    platform = platform or ("windows" if sys.platform == "win32" else "posix")
    d = install_dir
    if platform == "windows":
        ps = d.replace("'", "''")
        return {"platform": platform, "installDir": d, "session": [f"$env:DOTNET_ROOT = '{ps}'", f"$env:PATH = '{ps};' + $env:PATH"],
                "persistent": [f"[Environment]::SetEnvironmentVariable('DOTNET_ROOT', '{ps}', 'User')", "# then put the folder first in your user PATH: Settings > System > About > Advanced system settings > Environment Variables > Path (user), New, the folder above, move up"],
                "note": "Per-user only; no administrator rights. Do not use setx for PATH: it truncates long values."}
    q = shlex.quote(d)
    return {"platform": platform, "installDir": d, "session": [f"export DOTNET_ROOT={q}", f"export PATH={q}:$PATH"],
            "persistent": [f"echo 'export DOTNET_ROOT={d}' >> ~/.profile (quote the folder if it contains spaces)", f"echo 'export PATH=\"$DOTNET_ROOT:$PATH\"' >> ~/.profile"],
            "note": "Per-user only; no sudo."}
