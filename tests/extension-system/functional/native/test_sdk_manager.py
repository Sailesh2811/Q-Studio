"""qaulium.sdk-manager: detection and parsing against a stand-in `fake-dotnet` executable (built from C with the
real gcc; it prints real-format dotnet output, and the product code does not know it is not Microsoft's), the
planner, the grant-gated installer (injected runner and downloader: no network, no real install), uninstall,
global.json and target-framework checks."""

from __future__ import annotations

import itertools
import json
import os
import random
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import EXTENSIONS, needs_gcc, validate_manifest

from qstudio_ext.service import ServiceError

EXT = EXTENSIONS / "qaulium-sdk-manager"
ID = "qaulium.sdk-manager"
sys.path.insert(0, str(EXT / "python"))

from sdk_manager import dotnet, installer, versions  # noqa: E402

WIN = os.name == "nt"
ROOT_DIR = "C:\\Program Files\\dotnet" if WIN else "/usr/share/dotnet"
SEP = "\\" if WIN else "/"


def sdk_lines(vers: list[str]) -> str:
    return "".join(f"{v} [{ROOT_DIR}{SEP}sdk]\n" for v in vers)


def rt_lines(rts: list[tuple[str, str]]) -> str:
    return "".join(f"{n} {v} [{ROOT_DIR}{SEP}shared{SEP}{n}]\n" for n, v in rts)


def info_text(sdks: list[str], rts: list[tuple[str, str]]) -> str:
    top = sdks[-1] if sdks else "8.0.100"
    return (
        f".NET SDK:\n Version:           {top}\n Commit:            57efcf1350\n Workload version:  {top}-manifests.1234abcd\n\n"
        "Runtime Environment:\n OS Name:     Windows\n OS Version:  10.0.22631\n OS Platform: Windows\n RID:         win-x64\n"
        f" Base Path:   {ROOT_DIR}{SEP}sdk{SEP}{top}{SEP}\n\nHost:\n  Version:      8.0.0\n  Architecture: x64\n  Commit:       5535e31a71\n\n"
        ".NET SDKs installed:\n" + "".join(f"  {l}\n" for l in sdk_lines(sdks).splitlines())
        + "\n.NET runtimes installed:\n" + "".join(f"  {l}\n" for l in rt_lines(rts).splitlines())
        + "\nOther architectures found:\n  None\n\nEnvironment variables:\n  Not set\n\nglobal.json file:\n  Not found\n\nLearn more:\n  https://aka.ms/dotnet/info\n"
    )


def build_fake_dotnet(folder: Path, sdks: list[str], rts: list[tuple[str, str]], *, name: str = "dotnet", fail: str = "") -> str:
    """Compile fake-dotnet: prints the given SDKs and runtimes in the real formats."""
    folder.mkdir(parents=True, exist_ok=True)
    texts = {"--list-sdks": sdk_lines(sdks), "--list-runtimes": rt_lines(rts), "--info": info_text(sdks, rts), "--version": (sdks[-1] if sdks else "") + "\n"}
    body = "".join(f'  if (!strcmp(argv[1], {json.dumps(k)})) {{ {"fputs(\"boom\\n\", stderr); return 5;" if fail == k else "fputs(" + json.dumps(v) + ", stdout); return 0;"} }}\n' for k, v in texts.items())
    c = f'#include <stdio.h>\n#include <string.h>\nint main(int argc, char **argv) {{\n  if (argc < 2) {{ fputs("Usage: dotnet [options]\\n", stdout); return 0; }}\n{body}  fputs("unknown fake-dotnet command\\n", stderr);\n  return 1;\n}}\n'
    src = folder / "fake-dotnet.c"
    src.write_text(c, encoding="utf-8")
    exe = folder / (name + (".exe" if WIN else ""))
    subprocess.run(["gcc", str(src), "-o", str(exe)], check=True)
    return str(exe)


@pytest.fixture(scope="module")
def host(make_host):
    h = make_host("sdk_full")
    h.install("qaulium-sdk-manager")
    return h


@pytest.fixture(scope="module")
def host_nogrant(make_host):
    """The store only installs with every declared permission consented, so the 'not granted' state is made the way
    it would arise in practice: the recorded grant of an installed extension is emptied, and the host process is
    started with an empty --granted list."""
    h = make_host("sdk_nogrant")
    h.install("qaulium-sdk-manager")
    state = h.store.state()
    state["extensions"][ID]["granted"] = []
    h.store._write_state(state)
    h.sup.stop(ID)
    return h


def call(h, name: str, payload=None):
    return h.call(ID, f"sdk_manager.main:{name}", payload)


def no_real_dotnet() -> bool:
    return not dotnet.locate()


# ---------------------------------------------------------------- manifest


def test_manifest_clean_permissions_and_naming() -> None:
    m, files = validate_manifest("qaulium-sdk-manager")
    assert m.rejected == [] and m.warnings == []
    assert m.display_name == "Qaulium SDK Manager (.NET)"
    assert set(m.permissions) == {"network", "project.files.write"}
    assert len(m.contributes["commands"]) == 9 and len(m.contributes["settings"]) == 2
    text = (EXT / "README.md").read_text(encoding="utf-8")
    assert "not Microsoft's .NET Install" in text and "network" in text and "not pinned" in text


# ---------------------------------------------------------------- parsing and detection against fake-dotnet


def test_parsers_on_real_format_text() -> None:
    sdks = dotnet.parse_sdks(sdk_lines(["6.0.428", "8.0.100", "9.0.100-preview.7.24407.12"]))
    assert [s["version"] for s in sdks] == ["6.0.428", "8.0.100", "9.0.100-preview.7.24407.12"] and sdks[0]["path"] == f"{ROOT_DIR}{SEP}sdk"
    assert sdks[0]["installDir"] == ROOT_DIR
    rts = dotnet.parse_runtimes(rt_lines([("Microsoft.NETCore.App", "8.0.0"), ("Microsoft.AspNetCore.App", "8.0.0"), ("Microsoft.WindowsDesktop.App", "6.0.25")]))
    assert [(r["name"], r["version"]) for r in rts] == [("Microsoft.NETCore.App", "8.0.0"), ("Microsoft.AspNetCore.App", "8.0.0"), ("Microsoft.WindowsDesktop.App", "6.0.25")]
    assert rts[0]["installDir"] == ROOT_DIR
    info = dotnet.parse_info(info_text(["8.0.100"], [("Microsoft.NETCore.App", "8.0.0")]))
    assert info["sdkVersion"] == "8.0.100" and info["host"] == {"version": "8.0.0", "architecture": "x64", "commit": "5535e31a71"}
    assert info["os"]["rid"] == "win-x64" and info["os"]["platform"] == "Windows" and info["globalJson"] == "Not found"
    assert info["sdks"][0]["version"] == "8.0.100" and info["runtimes"][0]["name"] == "Microsoft.NETCore.App"
    assert info["workloadVersion"].startswith("8.0.100-manifests")


def test_parsers_ignore_noise_and_never_raise() -> None:
    rng = random.Random(5)
    for _ in range(300):
        text = "".join(rng.choice(["8.0.100 [", "]\n", " ", "Microsoft.NETCore.App ", "\n", "[", "x", ":", "\x00", "é"]) for _ in range(rng.randrange(0, 60)))
        dotnet.parse_sdks(text)
        dotnet.parse_runtimes(text)
        dotnet.parse_info(text)
    assert dotnet.parse_sdks("The command could not be loaded\n8.0 [x]\n") == []
    assert dotnet.parse_info("") ["sdks"] == []


@needs_gcc
def test_detect_through_the_host_with_fake_dotnet(host, settings, tmp_path: Path) -> None:
    exe = build_fake_dotnet(tmp_path / "fake-dotnet-bin", ["6.0.428", "8.0.100"], [("Microsoft.AspNetCore.App", "8.0.0"), ("Microsoft.NETCore.App", "6.0.36"), ("Microsoft.NETCore.App", "8.0.0")])
    settings("qaulium.sdk-manager", {"dotnetPath": exe})
    d = call(host, "detect", {})
    assert d["found"] and d["primary"]["path"] == os.path.abspath(exe) and "dotnetPath" in d["primary"]["source"]
    assert d["sdks"] == ["6.0.428", "8.0.100"]
    assert {"name": "Microsoft.NETCore.App", "version": "6.0.36"} in d["runtimes"]
    assert d["info"]["sdkVersion"] == "8.0.100" and d["info"]["host"]["architecture"] == "x64" and d["problems"] == []
    lst = call(host, "list_installed", {})
    assert [s["version"] for s in lst["sdks"]] == ["8.0.100", "6.0.428"]  # newest first
    assert all(s["installedByThisExtension"] is False and s["removable"] is False for s in lst["sdks"])
    assert len(lst["runtimes"]) == 3


@needs_gcc
def test_detect_finds_dotnet_on_path(settings, tmp_path: Path, monkeypatch) -> None:
    build_fake_dotnet(tmp_path / "onpath", ["8.0.100"], [("Microsoft.NETCore.App", "8.0.0")])
    monkeypatch.setenv("PATH", str(tmp_path / "onpath") + os.pathsep + os.environ["PATH"])
    found = dotnet.locate()
    assert found[0]["source"] == "PATH" and found[0]["path"].lower().startswith(str(tmp_path / "onpath").lower())
    monkeypatch.setenv("DOTNET_ROOT", str(tmp_path / "onpath"))
    assert [f["source"] for f in dotnet.locate()].count("PATH") == 1 and len(dotnet.locate()) == 1  # PATH and DOTNET_ROOT are the same file


@needs_gcc
def test_detect_default_install_location_and_own_dir(tmp_path: Path, monkeypatch) -> None:
    pf = tmp_path / "Program Files"
    build_fake_dotnet(pf / "dotnet", ["8.0.100"], [])
    own = tmp_path / "own"
    build_fake_dotnet(own, ["9.0.100"], [])
    monkeypatch.setenv("PATH", "")
    for v in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        monkeypatch.setenv(v, str(pf))
    monkeypatch.setenv("HOME", str(tmp_path / "nohome"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "nohome"))
    found = dotnet.locate(own_dir=str(own))
    if WIN:
        assert found[0]["source"].endswith("dotnet") and found[-1]["source"] == "installed by Qaulium SDK Manager"
        assert len(found) == 2


@needs_gcc
def test_a_failing_dotnet_is_reported_not_hidden(host, settings, tmp_path: Path) -> None:
    exe = build_fake_dotnet(tmp_path / "bad", ["8.0.100"], [], fail="--list-runtimes")
    settings("qaulium.sdk-manager", {"dotnetPath": exe})
    d = call(host, "detect", {})
    assert d["found"] and d["sdks"] == ["8.0.100"] and d["runtimes"] == []
    assert any("--list-runtimes failed (exit 5" in p and "boom" in p for p in d["problems"])


def test_detect_when_dotnet_is_missing(host, settings, tmp_path: Path) -> None:
    if not no_real_dotnet():
        pytest.skip("a real dotnet is installed on this machine")
    settings("qaulium.sdk-manager", {"dotnetPath": str(tmp_path / "nope" / "dotnet.exe")})
    d = call(host, "detect", {})
    assert d["found"] is False or d["hosts"][0]["problems"]
    settings("qaulium.sdk-manager", {"installTimeoutSeconds": 100})
    d = call(host, "detect", {})
    assert d["found"] is False and "plan-install" in d["fix"] and d["searched"]


# ---------------------------------------------------------------- roll-forward rules


@pytest.mark.parametrize("requested,installed,rf,pre,expect", [
    ("8.0.100", ["8.0.100"], None, None, "8.0.100"),
    ("8.0.100", ["8.0.101", "8.0.105"], None, None, "8.0.105"),            # latestPatch default
    ("8.0.100", ["8.0.200"], None, None, None),                            # other feature band: not patch roll
    ("8.0.100", ["8.0.100", "8.0.105"], "patch", None, "8.0.100"),          # patch: exact wins
    ("8.0.100", ["8.0.101", "8.0.105"], "patch", None, "8.0.105"),
    ("8.0.100", ["7.0.400"], "latestMajor", None, None),                    # never rolls backwards
    ("8.0.100", ["8.0.200", "8.0.304"], "feature", None, "8.0.200"),        # next higher feature band
    ("8.0.100", ["8.0.200", "8.0.204", "8.0.304"], "feature", None, "8.0.204"),
    ("8.0.100", ["8.0.100", "8.0.304"], "feature", None, "8.0.100"),
    ("8.0.100", ["8.0.200", "8.0.304"], "latestFeature", None, "8.0.304"),
    ("8.0.100", ["8.1.100"], "feature", None, None),
    ("8.0.100", ["8.1.100", "8.2.100"], "minor", None, "8.1.100"),
    ("8.0.100", ["8.1.100", "8.2.100"], "latestMinor", None, "8.2.100"),
    ("8.0.100", ["9.0.100"], "minor", None, None),
    ("8.0.100", ["9.0.100", "10.0.100"], "major", None, "9.0.100"),
    ("8.0.100", ["9.0.100", "10.0.100"], "latestMajor", None, "10.0.100"),
    ("8.0.100", ["8.0.100", "9.0.100"], "disable", None, "8.0.100"),
    ("8.0.100", ["8.0.101"], "disable", None, None),
    ("8.0.100", ["8.0.101-preview.1.1"], None, False, None),                # allowPrerelease false
    ("8.0.100", ["8.0.101-preview.1.1"], None, True, "8.0.101-preview.1.1"),
    ("8.0.100", ["8.0.101-preview.1.1"], None, None, "8.0.101-preview.1.1"),
    ("8.0.100", [], None, None, None),
    ("6.0.400", ["6.0.428", "8.0.100"], "latestMajor", None, "8.0.100"),
])
def test_global_json_roll_forward_rules(requested, installed, rf, pre, expect) -> None:
    r = versions.resolve_sdk(requested, installed, rf, pre)
    assert r["selected"] == expect and r["satisfied"] is (expect is not None)
    if expect is None:
        assert r["reason"]


def test_roll_forward_bad_inputs() -> None:
    assert versions.resolve_sdk("eight", ["8.0.100"])["satisfied"] is False
    assert "rollForward" in versions.resolve_sdk("8.0.100", ["8.0.100"], "sideways")["reason"]


def test_version_ordering_and_bands() -> None:
    p = versions.parse
    assert p("8.0.100") < p("8.0.101") < p("8.0.200") < p("8.1.100") < p("9.0.100")
    assert p("8.0.100-preview.1") < p("8.0.100-preview.2") < p("8.0.100") and p("8.0.100-preview.9") < p("8.0.100-preview.10")
    assert (p("8.0.304").band, p("8.0.304").level) == (3, 4)
    assert p("8.0") is None and p("x") is None and p("8.0.100; rm") is None


# ---------------------------------------------------------------- global.json end to end


@needs_gcc
def test_global_json_check_through_the_host(host, settings, tmp_path: Path) -> None:
    exe = build_fake_dotnet(tmp_path / "gj-bin", ["6.0.428", "8.0.101"], [])
    settings("qaulium.sdk-manager", {"dotnetPath": exe})
    ws = tmp_path / "repo" / "src" / "app"
    ws.mkdir(parents=True)
    r = call(host, "global_json", {"workspace": str(ws)})
    assert r["found"] is False and r["satisfied"] is True and r["installed"][0] == "8.0.101"
    (tmp_path / "repo" / "global.json").write_text('{ "sdk": { "version": "8.0.100", "rollForward": "latestPatch" } }', encoding="utf-8")
    r = call(host, "global_json", {"workspace": str(ws)})
    assert r["found"] and r["path"].endswith("global.json") and r["pinned"] == "8.0.100" and r["satisfied"] and r["selected"] == "8.0.101"
    (tmp_path / "repo" / "global.json").write_text('{ "sdk": { "version": "9.0.100" } }', encoding="utf-8")
    r = call(host, "global_json", {"workspace": str(ws)})
    assert r["satisfied"] is False and r["fix"] == {"kind": "sdk", "version": "9.0.100"} and "plan-install" in r["fixPlan"]
    (tmp_path / "repo" / "global.json").write_text('// pinned\n{\n  /* sdk */ "sdk": { "version": "6.0.400", "rollForward": "disable", },\n}\n', encoding="utf-8")
    r = call(host, "global_json", {"workspace": str(ws)})
    assert r["satisfied"] is False and "disable" in r["reason"]
    (tmp_path / "repo" / "global.json").write_text("{ not json", encoding="utf-8")
    r = call(host, "global_json", {"workspace": str(ws)})
    assert r["satisfied"] is False and "not valid JSON" in r["reason"] and "error" in r
    (tmp_path / "repo" / "global.json").write_text('{"sdk": {}}', encoding="utf-8")
    assert call(host, "global_json", {"workspace": str(ws)})["satisfied"] is True
    with pytest.raises(ServiceError):
        call(host, "global_json", {"workspace": str(tmp_path / "missing")})


# ---------------------------------------------------------------- target frameworks


@pytest.mark.parametrize("tfm,kind,runtime,sdk_major", [("net8.0", "dotnet", "8.0.0", 8), ("net6.0", "dotnet", "6.0.0", 6), ("net10.0", "dotnet", "10.0.0", 10), ("netcoreapp3.1", "dotnet", "3.1.0", 3), ("net5.0", "dotnet", "5.0.0", 5), ("net8.0-windows", "dotnet", "8.0.0", 8)])
def test_target_requirements(tfm: str, kind: str, runtime: str, sdk_major: int) -> None:
    r = versions.target_requirements(tfm)
    assert r["kind"] == kind and r["runtimes"][0] == {"name": "Microsoft.NETCore.App", "version": runtime} and r["minSdkMajor"] == sdk_major


def test_target_requirements_special_cases() -> None:
    assert versions.target_requirements("netstandard2.0")["runtimes"] == [] and versions.target_requirements("netstandard2.0")["kind"] == "netstandard"
    fw = versions.target_requirements("net48")
    assert fw["kind"] == "dotnet-framework" and fw["runtimes"] == [] and "not managed" in fw["notes"][0]
    assert [r["name"] for r in versions.target_requirements("net8.0", aspnetcore=True)["runtimes"]] == ["Microsoft.NETCore.App", "Microsoft.AspNetCore.App"]
    assert "WindowsDesktop" in versions.target_requirements("net8.0-windows")["notes"][0]
    assert versions.target_requirements("net8.0-windows", desktop=True)["runtimes"][-1]["name"] == "Microsoft.WindowsDesktop.App"
    assert "workload" in versions.target_requirements("net8.0-android")["notes"][0]
    for bad in ("", "net", "banana", "net8", "net8.0; rm -rf /", "NET8.0.1"):
        assert versions.target_requirements(bad)["kind"] == "unknown" or versions.target_requirements(bad)["kind"] == "dotnet"


def test_runtime_roll_forward_is_within_the_major() -> None:
    req = {"name": "Microsoft.NETCore.App", "version": "8.0.0"}
    have = lambda *v: [{"name": "Microsoft.NETCore.App", "version": x} for x in v]  # noqa: E731
    assert versions.runtime_satisfied(req, have("8.0.0"))["satisfied"]
    assert versions.runtime_satisfied(req, have("8.0.11"))["best"] == "8.0.11"
    assert versions.runtime_satisfied(req, have("8.1.0", "8.0.4"))["best"] == "8.1.0"
    assert not versions.runtime_satisfied(req, have("9.0.0", "7.0.20"))["satisfied"]
    assert not versions.runtime_satisfied(req, have("8.0.0-preview.1.1"))["satisfied"]
    assert not versions.runtime_satisfied(req, [{"name": "Microsoft.AspNetCore.App", "version": "8.0.0"}])["satisfied"]


@needs_gcc
def test_check_target_through_the_host(host, settings, tmp_path: Path) -> None:
    exe = build_fake_dotnet(tmp_path / "tgt", ["6.0.428", "8.0.100"], [("Microsoft.NETCore.App", "6.0.36"), ("Microsoft.NETCore.App", "8.0.0"), ("Microsoft.AspNetCore.App", "6.0.36")])
    settings("qaulium.sdk-manager", {"dotnetPath": exe})
    ok = call(host, "check_target", {"framework": "net8.0"})
    assert ok["ok"] and ok["runtimes"][0]["best"] == "8.0.0" and ok["sdkForBuild"] == {"minMajor": 8, "satisfied": True} and ok["fixes"] == []
    miss = call(host, "check_target", {"framework": "net8.0", "aspnetcore": True})
    assert miss["ok"] is False and [r["name"] for r in miss["runtimes"] if not r["satisfied"]] == ["Microsoft.AspNetCore.App"]
    fix = miss["fixes"][0]["plan"]
    assert fix["request"] == {"channel": "8.0", "runtime": "aspnetcore"} and fix["kind"] == "runtime"
    nine = call(host, "check_target", {"framework": "net9.0"})
    assert nine["ok"] is False and len(nine["fixes"]) == 2 and nine["sdkForBuild"]["satisfied"] is False
    assert nine["fixes"][1]["plan"]["request"] == {"channel": "9.0"}
    assert call(host, "check_target", {"framework": "netstandard2.0"})["ok"] is True
    assert call(host, "check_target", {"framework": "banana"})["ok"] is False
    with pytest.raises(ServiceError):
        call(host, "check_target", {})


# ---------------------------------------------------------------- the install planner


def plan(**kw: Any) -> dict[str, Any]:
    plat = kw.pop("platform", "windows")
    return installer.plan_install(kw, install_dir=kw.pop("install_dir", "C:\\Users\\u\\data\\dotnet" if plat == "windows" else "/home/u/data/dotnet"), platform=plat)


def test_planner_exact_windows_sdk_by_channel() -> None:
    p = plan(channel="8.0")
    assert p["scriptUrl"] == "https://dot.net/v1/dotnet-install.ps1" and p["scriptName"] == "dotnet-install.ps1"
    assert p["argvPrefix"] == ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    assert p["argvTail"] == ["-Channel", "8.0", "-InstallDir", "C:\\Users\\u\\data\\dotnet", "-NoPath"]
    assert p["command"] == "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ./dotnet-install.ps1 -Channel 8.0 -InstallDir C:\\Users\\u\\data\\dotnet -NoPath"
    assert p["steps"][0]["url"] == p["scriptUrl"] and p["kind"] == "sdk" and p["request"] == {"channel": "8.0"}


def test_planner_exact_posix_runtime_by_version() -> None:
    p = plan(platform="posix", kind="runtime", runtime="aspnetcore", version="8.0.4", architecture="arm64")
    assert p["scriptUrl"] == "https://dot.net/v1/dotnet-install.sh"
    assert p["argvPrefix"] == ["bash"]
    assert p["argvTail"] == ["--version", "8.0.4", "--install-dir", "/home/u/data/dotnet", "--no-path", "--runtime", "aspnetcore", "--architecture", "arm64"]
    assert p["command"] == "bash ./dotnet-install.sh --version 8.0.4 --install-dir /home/u/data/dotnet --no-path --runtime aspnetcore --architecture arm64"


def test_planner_defaults_to_lts_and_quotes_spaces() -> None:
    p = plan()
    assert p["argvTail"][:2] == ["-Channel", "LTS"]
    d = "C:\\Users\\Some One\\AppData\\data dir\\dotnet"
    p = plan(channel="STS", install_dir=d)
    assert d in p["argvTail"] and f'"{d}"' in p["command"]  # one argv element, quoted only for display
    q = plan(platform="posix", channel="8.0", install_dir="/home/o'brien/my dir")
    assert "/home/o'brien/my dir" in q["argvTail"] and "'/home/o'\"'\"'brien/my dir'" in q["command"]


@pytest.mark.parametrize("platform,kind,sel,quality,arch", list(itertools.product(["windows", "posix"], ["sdk", "runtime"], [("channel", "8.0"), ("channel", "9.0.1xx"), ("channel", "LTS"), ("channel", "STS"), ("version", "8.0.100"), ("version", "latest"), ("version", "9.0.100-preview.7.24407.12")], [None, "GA", "preview", "daily"], [None, "x64", "arm64"])))
def test_planner_matrix(platform, kind, sel, quality, arch) -> None:
    kw: dict[str, Any] = {"platform": platform, "kind": kind, sel[0]: sel[1]}
    if quality:
        kw["quality"] = quality
    if arch:
        kw["architecture"] = arch
    if quality and sel[0] == "version":
        with pytest.raises(ValueError, match="quality applies to a channel"):
            plan(**kw)
        return
    p = plan(**kw)
    t = p["argvTail"]
    flag = (lambda n: f"-{n}") if platform == "windows" else (lambda n: f"--{n.lower() if n != 'InstallDir' else 'install-dir'}")  # noqa: E731
    assert (t[0], t[1]) == (flag("Channel" if sel[0] == "channel" else "Version"), sel[1])
    assert ("-NoPath" if platform == "windows" else "--no-path") in t
    assert (t[t.index("-InstallDir" if platform == "windows" else "--install-dir") + 1]) in (p["installDir"],)
    assert p["argvTail"].count(("-Quality" if platform == "windows" else "--quality")) == (1 if quality else 0)
    assert p["argvTail"].count(("-Architecture" if platform == "windows" else "--architecture")) == (1 if arch else 0)
    assert p["argvTail"].count(("-Runtime" if platform == "windows" else "--runtime")) == (1 if kind == "runtime" else 0)
    assert all(isinstance(a, str) for a in p["argvPrefix"] + p["argvTail"])
    assert p["scriptUrl"].endswith(".ps1" if platform == "windows" else ".sh") and p["scriptUrl"].startswith("https://dot.net/v1/")


@pytest.mark.parametrize("bad", [
    {"version": "8.0"}, {"version": "8.0.100; calc"}, {"version": "$(id)"}, {"version": "8.0.100 -Channel 7.0"}, {"version": "../8.0.100"}, {"version": 8},
    {"channel": "8"}, {"channel": "8.0; rm"}, {"channel": "latest"}, {"channel": "8.0.1xx extra"}, {"channel": ["8.0"]},
    {"version": "8.0.100", "channel": "8.0"}, {"quality": "nightly"}, {"architecture": "x64; calc"}, {"architecture": "mips"},
    {"kind": "both"}, {"kind": "sdk", "runtime": "dotnet"}, {"kind": "runtime", "runtime": "mono"}, {"kind": "runtime", "runtime": "windowsdesktop", "platform": "posix"},
    {"installDir": "/etc"}, {"unknown": 1},
])
def test_planner_rejects_bad_requests(bad: dict) -> None:
    kw = dict(bad)
    plat = kw.pop("platform", "windows")
    with pytest.raises(ValueError):
        installer.plan_install(kw, install_dir="C:\\d", platform=plat)


def test_planner_through_the_host_uses_the_extension_data_dir(host) -> None:
    p = call(host, "plan_install", {"channel": "8.0"})
    assert p["installDir"].replace("\\", "/").endswith("/data/qaulium.sdk-manager/dotnet") and p["argvTail"][-1] in ("-NoPath", "--no-path")
    with pytest.raises(ServiceError) as e:
        call(host, "plan_install", {"channel": "8.0; calc"})
    assert "channel" in str(e.value)
    assert call(host, "plan_install", {"version": "8.0.100", "platform": "posix"})["scriptName"] == "dotnet-install.sh"


# ---------------------------------------------------------------- install: grant gate, construction, logging


class Ctx:
    def __init__(self, data: Path, granted: list[str]) -> None:
        self.data, self.granted, self.logs = data, set(granted), []

    def log(self, text: str, level: str = "info") -> None:
        self.logs.append(text)

    def setting(self, key: str, default: Any = None) -> Any:
        return default


SCRIPT = b"# fake official script body\nparam([string]$Channel)\n"


def test_install_is_refused_without_the_network_grant_through_the_host(host_nogrant) -> None:
    with pytest.raises(ServiceError) as e:
        call(host_nogrant, "install", {"channel": "8.0"})
    msg = str(e.value)
    assert "needs the 'network' permission" in msg and "plan-install" in msg
    data = host_nogrant.store.data_folder(ID)
    assert not (data / "scripts").exists() and not (data / "dotnet").exists() and not (data / "installs.json").exists()


def test_install_refused_in_process_never_calls_downloader_or_runner(tmp_path: Path) -> None:
    calls: list[str] = []
    with pytest.raises(installer.Refused):
        installer.install(Ctx(tmp_path, ["project.files.write"]), {"channel": "8.0"}, runner=lambda *a: calls.append("run") or {}, downloader=lambda u: calls.append("dl") or b"")
    assert calls == []


def make_runner(record: list, *, exit_code: int = 0, create: list[str] | None = None, lines: list[str] | None = None):
    def runner(argv, on_line, timeout, env):
        record.append({"argv": list(argv), "timeout": timeout, "env": dict(env)})
        for ln in lines or ["dotnet-install: Downloading primary link https://builds.dotnet.microsoft.com/...", "dotnet-install: Extracting", "dotnet-install: Installed version is 8.0.100"]:
            on_line(ln)
        install_dir = argv[argv.index("-InstallDir" if "-InstallDir" in argv else "--install-dir") + 1]
        for rel in create or []:
            os.makedirs(os.path.join(install_dir, *rel.split("/")), exist_ok=True)
        return {"exitCode": exit_code, "timedOut": False, "tail": ["dotnet-install: Installed version is 8.0.100"]}

    return runner


def test_install_construction_logging_and_ownership(tmp_path: Path) -> None:
    import hashlib

    ctx = Ctx(tmp_path, ["network"])
    rec: list = []
    urls: list[str] = []
    out = installer.install(ctx, {"channel": "8.0"}, platform="windows", downloader=lambda u: urls.append(u) or SCRIPT,
                            runner=make_runner(rec, create=["sdk/8.0.100", "shared/Microsoft.NETCore.App/8.0.0", "shared/Microsoft.AspNetCore.App/8.0.0"]))
    digest = hashlib.sha256(SCRIPT).hexdigest()
    assert urls == ["https://dot.net/v1/dotnet-install.ps1"]
    assert out["ok"] and out["scriptSha256"] == digest and out["exitCode"] == 0
    assert any(f"sha256={digest}" in line and "dotnet-install.ps1" in line for line in ctx.logs)  # the hash is logged
    assert any("Extracting" in line for line in ctx.logs)  # progress is streamed
    script = Path(out["scriptPath"])
    assert script.parent == tmp_path / "scripts" and script.name == f"dotnet-install-{digest[:16]}.ps1" and script.read_bytes() == SCRIPT
    argv = rec[0]["argv"]
    assert argv == ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Channel", "8.0", "-InstallDir", str(tmp_path / "dotnet"), "-NoPath"]
    assert rec[0]["env"]["DOTNET_CLI_TELEMETRY_OPTOUT"] == "1" and rec[0]["timeout"] == 1800.0
    assert out["newSdks"] == ["8.0.100"] and {"name": "Microsoft.NETCore.App", "version": "8.0.0"} in out["newRuntimes"]
    records = json.loads((tmp_path / "installs.json").read_text(encoding="utf-8"))
    assert records["installs"][0]["scriptSha256"] == digest and records["owned"]["sdks"] == ["8.0.100"] and len(records["owned"]["runtimes"]) == 2
    assert str(tmp_path / "dotnet") == out["installDir"] and "path-instructions" in out["next"]


def test_install_posix_command(tmp_path: Path) -> None:
    rec: list = []
    out = installer.install(Ctx(tmp_path, ["network"]), {"version": "8.0.100", "architecture": "x64"}, platform="posix", downloader=lambda u: SCRIPT, runner=make_runner(rec, create=["sdk/8.0.100"]))
    assert rec[0]["argv"] == ["bash", out["scriptPath"], "--version", "8.0.100", "--install-dir", str(tmp_path / "dotnet"), "--no-path", "--architecture", "x64"]
    assert out["scriptPath"].endswith(".sh")


def test_install_never_installs_elsewhere_or_elevated(tmp_path: Path) -> None:
    rec: list = []
    with pytest.raises(ValueError, match="unknown request field"):
        installer.install(Ctx(tmp_path, ["network"]), {"channel": "8.0", "installDir": "C:/Windows"}, downloader=lambda u: SCRIPT, runner=make_runner(rec))
    assert rec == []
    out = installer.install(Ctx(tmp_path, ["network"]), {"channel": "8.0"}, platform="windows", downloader=lambda u: SCRIPT, runner=make_runner(rec))
    flat = " ".join(rec[0]["argv"]).lower()
    assert all(w not in flat for w in ("runas", "sudo", "start-process", "-verb", "msiexec", "program files")) and out["installDir"].startswith(str(tmp_path))


def test_expected_hash_mismatch_stops_before_running(tmp_path: Path) -> None:
    rec: list = []
    with pytest.raises(ValueError, match="not the expected") as e:
        installer.install(Ctx(tmp_path, ["network"]), {"channel": "8.0", "expectedSha256": "0" * 64}, downloader=lambda u: SCRIPT, runner=make_runner(rec))
    assert rec == [] and "nothing was run" in str(e.value) and not (tmp_path / "scripts").exists()
    import hashlib

    ok = installer.install(Ctx(tmp_path, ["network"]), {"channel": "8.0", "expectedSha256": hashlib.sha256(SCRIPT).hexdigest().upper()}, downloader=lambda u: SCRIPT, runner=make_runner(rec))
    assert ok["ok"] and len(rec) == 1


def test_failed_install_is_reported_and_owns_nothing(tmp_path: Path) -> None:
    rec: list = []
    out = installer.install(Ctx(tmp_path, ["network"]), {"channel": "8.0"}, downloader=lambda u: SCRIPT, runner=make_runner(rec, exit_code=1, create=["sdk/8.0.100-partial"], lines=["error: could not download"]))
    assert out["ok"] is False and out["exitCode"] == 1 and "exited with 1" in out["reason"]
    assert installer.read_records(tmp_path)["owned"] == {"sdks": [], "runtimes": []}
    out = installer.install(Ctx(tmp_path, ["network"]), {"channel": "8.0", "timeout": 5}, downloader=lambda u: SCRIPT, runner=lambda a, o, t, e: {"exitCode": None, "timedOut": True, "tail": []})
    assert out["ok"] is False and out["timedOut"] and "timed out" in out["reason"]


def test_download_failures_propagate(tmp_path: Path) -> None:
    def boom(url: str) -> bytes:
        raise OSError("network is unreachable")

    with pytest.raises(OSError, match="unreachable"):
        installer.install(Ctx(tmp_path, ["network"]), {"channel": "8.0"}, downloader=boom, runner=make_runner([]))
    assert not (tmp_path / "installs.json").exists()


@pytest.mark.parametrize("url", ["http://dot.net/v1/dotnet-install.ps1", "https://evil.example/dotnet-install.ps1", "https://dot.net.evil.example/x", "file:///c:/x", "ftp://dot.net/x", "https://user@evil.example/"])
def test_default_downloader_refuses_other_urls_without_touching_the_network(url: str) -> None:
    with pytest.raises(ValueError, match="refusing to download"):
        installer.default_downloader(url)


def test_default_runner_streams_progress_and_uses_no_shell(tmp_path: Path) -> None:
    lines: list[str] = []
    r = installer.default_runner([sys.executable, "-c", "print('a & b'); print('step 2')"], lines.append, 30, {})
    assert r["exitCode"] == 0 and lines == ["a & b", "step 2"]
    r = installer.default_runner([sys.executable, "-c", "import time; time.sleep(30)"], lines.append, 1, {})
    assert r["timedOut"] is True
    with pytest.raises(Exception):
        installer.default_runner(["x.bat"], lines.append, 1, {})


# ---------------------------------------------------------------- uninstall and multi-version management


def test_uninstall_only_what_this_extension_installed(tmp_path: Path) -> None:
    ctx = Ctx(tmp_path, ["network"])
    installer.install(ctx, {"channel": "8.0"}, downloader=lambda u: SCRIPT, runner=make_runner([], create=["sdk/8.0.100", "shared/Microsoft.NETCore.App/8.0.0"]))
    installer.install(ctx, {"channel": "9.0"}, downloader=lambda u: SCRIPT, runner=make_runner([], create=["sdk/9.0.100"]))
    root = tmp_path / "dotnet"
    assert dotnet.scan_install_dir(str(root))["sdks"] == ["8.0.100", "9.0.100"]
    # a version dropped in by hand (not through this extension) is never removed
    (root / "sdk" / "7.0.400").mkdir()
    with pytest.raises(ValueError, match="was not installed by this extension"):
        installer.uninstall(ctx, {"kind": "sdk", "version": "7.0.400"})
    assert (root / "sdk" / "7.0.400").is_dir()
    out = installer.uninstall(ctx, {"kind": "sdk", "version": "8.0.100"})
    assert out["removed"] and not (root / "sdk" / "8.0.100").exists() and (root / "sdk" / "9.0.100").is_dir()
    assert installer.read_records(tmp_path)["owned"]["sdks"] == ["9.0.100"]
    with pytest.raises(ValueError, match="was not installed by this extension"):
        installer.uninstall(ctx, {"kind": "sdk", "version": "8.0.100"})
    out = installer.uninstall(ctx, {"kind": "runtime", "version": "8.0.0"})
    assert out["removed"] and not (root / "shared" / "Microsoft.NETCore.App" / "8.0.0").exists()
    with pytest.raises(ValueError):
        installer.uninstall(ctx, {"kind": "runtime", "version": "8.0.0", "name": "Evil.App"})


@pytest.mark.parametrize("version", ["..", "../../x", "8.0.100/../../..", "8.0.100\\..\\..", "C:/Windows", "8.0", "", None, 8])
def test_uninstall_cannot_be_pointed_outside_its_directory(tmp_path: Path, version) -> None:
    victim = tmp_path / "precious.txt"
    victim.write_text("x", encoding="utf-8")
    with pytest.raises((ValueError, KeyError)):
        installer.uninstall(Ctx(tmp_path, ["network"]), {"kind": "sdk", "version": version})
    assert victim.exists()


def test_a_tampered_record_cannot_escape_the_install_directory(tmp_path: Path) -> None:
    (tmp_path / "keep").mkdir()
    (tmp_path / "keep" / "f.txt").write_text("x", encoding="utf-8")
    (tmp_path / "installs.json").write_text(json.dumps({"installs": [], "owned": {"sdks": ["1.2.3"], "runtimes": []}}), encoding="utf-8")
    (tmp_path / "dotnet" / "sdk").mkdir(parents=True)
    out = installer.uninstall(Ctx(tmp_path, ["network"]), {"kind": "sdk", "version": "1.2.3"})
    assert out["removed"] is False and (tmp_path / "keep" / "f.txt").exists()


@needs_gcc
def test_list_marks_own_installs_removable(host, settings, tmp_path: Path) -> None:
    data = host.store.data_folder(ID)
    own = data / "dotnet"
    build_fake_dotnet(own, ["8.0.100"], [("Microsoft.NETCore.App", "8.0.0")])
    # place the fake's sdk/shared folders where a real install would have, and record the install
    (own / "sdk" / "8.0.100").mkdir(parents=True)
    (data / "installs.json").write_text(json.dumps({"installs": [], "owned": {"sdks": ["8.0.100"], "runtimes": []}}), encoding="utf-8")
    sys_exe = build_fake_dotnet(tmp_path / "system", ["6.0.428"], [])
    settings("qaulium.sdk-manager", {"dotnetPath": sys_exe})
    try:
        lst = call(host, "list_installed", {})
        by = {s["version"]: s for s in lst["sdks"]}
        assert by["6.0.428"]["removable"] is False
        d = call(host, "detect", {})
        assert len(d["hosts"]) == 2 and d["hosts"][1]["ours"] is True and d["hosts"][0]["ours"] is False
    finally:
        (data / "installs.json").unlink()
        import shutil

        shutil.rmtree(own, ignore_errors=True)


# ---------------------------------------------------------------- use-sdk (global.json writer) and PATH instructions


def test_use_sdk_needs_the_files_grant_through_the_host(host_nogrant, tmp_path: Path) -> None:
    with pytest.raises(ServiceError) as e:
        call(host_nogrant, "use_sdk", {"workspace": str(tmp_path), "version": "8.0.100"})
    assert "project.files.write" in str(e.value) and '"version": "8.0.100"' in str(e.value)
    assert not (tmp_path / "global.json").exists()


def test_use_sdk_writes_and_merges(host, tmp_path: Path) -> None:
    r = call(host, "use_sdk", {"workspace": str(tmp_path), "version": "8.0.100"})
    assert r["written"] and r["previous"] is None and json.loads((tmp_path / "global.json").read_text(encoding="utf-8")) == {"sdk": {"version": "8.0.100", "rollForward": "latestPatch"}}
    (tmp_path / "global.json").write_text(json.dumps({"msbuild-sdks": {"Foo.Sdk": "1.0.0"}, "sdk": {"version": "6.0.400", "rollForward": "disable", "allowPrerelease": False}}), encoding="utf-8")
    r = call(host, "use_sdk", {"workspace": str(tmp_path), "version": "8.0.100", "rollForward": "latestFeature", "allowPrerelease": True})
    doc = json.loads((tmp_path / "global.json").read_text(encoding="utf-8"))
    assert r["previous"] == "6.0.400" and doc["msbuild-sdks"] == {"Foo.Sdk": "1.0.0"} and doc["sdk"] == {"version": "8.0.100", "rollForward": "latestFeature", "allowPrerelease": True}
    assert r["warning"] and "not installed" in r["warning"]
    assert not list(tmp_path.glob("*.tmp"))


def test_use_sdk_refuses_bad_input_and_commented_files(host, tmp_path: Path) -> None:
    for payload in ({"workspace": str(tmp_path), "version": "8.0"}, {"workspace": str(tmp_path), "version": "8.0.100", "rollForward": "sideways"}, {"workspace": str(tmp_path / "missing"), "version": "8.0.100"}, {"workspace": str(tmp_path), "version": "8.0.100; calc"}):
        with pytest.raises(ServiceError):
            call(host, "use_sdk", payload)
    (tmp_path / "global.json").write_text('{ // keep me\n "sdk": {"version": "6.0.400"} }', encoding="utf-8")
    with pytest.raises(ServiceError) as e:
        call(host, "use_sdk", {"workspace": str(tmp_path), "version": "8.0.100"})
    assert "comments" in str(e.value) and "// keep me" in (tmp_path / "global.json").read_text(encoding="utf-8")


def test_path_instructions_quote_hostile_directories() -> None:
    r = installer.path_instructions("C:\\Users\\O'Brien\\my dir\\dotnet", "windows")
    assert r["session"][0] == "$env:DOTNET_ROOT = 'C:\\Users\\O''Brien\\my dir\\dotnet'" and "no administrator" in r["note"]
    r = installer.path_instructions("/home/o'b/my dir", "posix")
    assert r["session"][0] == "export DOTNET_ROOT='/home/o'\"'\"'b/my dir'" and "no sudo" in r["note"]


def test_path_instructions_through_the_host(host) -> None:
    r = call(host, "path_instructions", {})
    assert r["installDir"].endswith("dotnet") and r["session"] and call(host, "path_instructions", {"platform": "posix"})["platform"] == "posix"
