"""qaulium.cpp-tools: build, run, format, debugger preparation, and path/argument injection safety."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import EXTENSIONS, needs_gcc

from qstudio_ext.service import ServiceError

EXT = EXTENSIONS / "qaulium-cpp-tools"
ID = "qaulium.cpp-tools"
sys.path.insert(0, str(EXT / "python"))

HELLO_C = '#include <stdio.h>\nint main(int argc, char **argv) {\n    char buf[64] = "";\n    if (!fgets(buf, sizeof buf, stdin)) buf[0] = 0;\n    printf("hello %d:%s", argc - 1, buf);\n    for (int i = 1; i < argc; i++) printf("[%s]", argv[i]);\n    fprintf(stderr, "to stderr");\n    return 3;\n}\n'
HELLO_CPP = "#include <iostream>\nint main() { std::cout << \"cpp ok\" << std::endl; return 0; }\n"

CRLF, LF = chr(13) + chr(10), chr(10)
NASTY_NAMES = ["with space.c", "ünï côdé.c", "a&b;c.c", "x$(y).c", "p%PATH%q.c", "q^r!s,t.c", "it's.c", "(paren).c"]


@pytest.fixture(scope="module")
def host(make_host):
    h = make_host("cppbuild")
    h.install("qaulium-cpp-tools")
    return h


def call(host, name: str, payload=None):
    return host.call(ID, f"cpp_tools.main:{name}", payload)


class Ctx:
    def __init__(self, data: Path, settings: dict | None = None) -> None:
        self.data, self._s, self.logs = data, settings or {}, []

    def setting(self, key, default=None):
        return self._s.get(key, default)

    def log(self, text, level="info"):
        self.logs.append(text)


@needs_gcc
def test_build_and_run_c_with_args_stdin_and_exit_code(host, tmp_path: Path) -> None:
    src = tmp_path / "hello.c"
    src.write_text(HELLO_C, encoding="utf-8")
    b = call(host, "build", {"path": str(src)})
    assert b["ok"] and os.path.isfile(b["output"]) and b["diagnostics"] == [] and b["command"][0].lower().endswith(("gcc", "gcc.exe"))
    r = call(host, "run", {"path": str(src), "args": ["one", "two words", "a&b"], "stdin": "input\n"})
    assert r["ran"] and r["exitCode"] == 3 and r["stdout"].replace(CRLF, LF) == "hello 3:input\n[one][two words][a&b]" and r["stderr"] == "to stderr"


@needs_gcc
def test_build_cpp_uses_gpp_and_reports_diagnostics(host, tmp_path: Path) -> None:
    ok = tmp_path / "a.cpp"
    ok.write_text(HELLO_CPP, encoding="utf-8")
    r = call(host, "run", {"path": str(ok)})
    assert r["ran"] and r["stdout"].strip() == "cpp ok" and r["build"]["command"][0].lower().endswith(("g++", "g++.exe"))
    bad = tmp_path / "bad.c"
    bad.write_text("int main(void) {\n  return nope;\n}\n", encoding="utf-8")
    r = call(host, "run", {"path": str(bad)})
    assert r["ran"] is False and r["reason"].startswith("the build failed")
    assert r["diagnostics"][0]["severity"] == "error" and r["diagnostics"][0]["line"] == 2 and "nope" in r["diagnostics"][0]["message"]


@needs_gcc
def test_run_stops_a_runaway_program(host, tmp_path: Path) -> None:
    src = tmp_path / "loop.c"
    src.write_text("int main(void) { for (;;) {} }\n", encoding="utf-8")
    r = call(host, "run", {"path": str(src), "runTimeout": 1})
    assert r["ran"] and r["timedOut"] is True and r["exitCode"] is None


@needs_gcc
def test_run_output_is_capped(host, tmp_path: Path) -> None:
    src = tmp_path / "flood.c"
    src.write_text('#include <stdio.h>\nint main(void) { for (int i = 0; i < 400000; i++) puts("0123456789abcdef0123456789abcdef"); return 0; }\n', encoding="utf-8")
    r = call(host, "run", {"path": str(src), "runTimeout": 30})
    assert r["truncated"] is True and len(r["stdout"]) <= 512 * 1024


@needs_gcc
def test_build_of_unsaved_text_keeps_relative_includes(host, tmp_path: Path) -> None:
    (tmp_path / "val.h").write_text("#define VAL 7\n", encoding="utf-8")
    (tmp_path / "m.c").write_text("old text that does not compile {{{\n", encoding="utf-8")
    r = call(host, "build", {"path": str(tmp_path / "m.c"), "text": '#include "val.h"\nint main(void) { return VAL; }\n'})
    assert r["ok"], r["stderr"]
    assert subprocess.run([r["output"]]).returncode == 7


@needs_gcc
@pytest.mark.parametrize("flag", ["-fplugin=evil.dll", "-wrapper", "@response.txt", "-o", "-B/tmp", "-specs=x", "-Xlinker", "--sysroot=/", "-fwrapper"])
def test_build_refuses_dangerous_flags(host, tmp_path: Path, flag: str) -> None:
    src = tmp_path / "f.c"
    src.write_text("int main(void){return 0;}\n", encoding="utf-8")
    with pytest.raises(ServiceError) as e:
        call(host, "build", {"path": str(src), "flags": [flag]})
    assert "not allowed" in str(e.value)


@needs_gcc
def test_build_accepts_safe_flags(host, tmp_path: Path) -> None:
    src = tmp_path / "f.c"
    src.write_text("#ifndef GO\n#error no GO\n#endif\nint main(void){return 0;}\n", encoding="utf-8")
    assert call(host, "build", {"path": str(src), "flags": ["-O2", "-g", "-Wextra", "-DGO=1", "-pthread"]})["ok"]


@needs_gcc
@pytest.mark.parametrize("name", NASTY_NAMES)
def test_nasty_file_names_never_reach_a_shell(host, tmp_path: Path, name: str) -> None:
    if os.name == "nt" and any(c in name for c in '"<>|*?'):
        pytest.skip("not a legal Windows file name")
    d = tmp_path / ("dir " + name[:3] + "ü")
    d.mkdir()
    src = d / name
    src.write_text(HELLO_C, encoding="utf-8")
    r = call(host, "run", {"path": str(src), "args": [name]})
    assert r["ran"], r
    if os.name == "nt" and not name.isascii():
        assert r["stdout"].startswith("hello 1:[")  # a MinGW program receives argv in the ANSI code page; the path itself worked
    else:
        assert r["stdout"] == f"hello 1:[{name}]"
    # the linter path, too
    lint = call(host, "lint", {"text": "int main(void){ int u; return 0; }\n", "language": "c", "path": str(src)})
    assert lint["diagnostics"] and lint["diagnostics"][0]["severity"] == "warning"
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == []  # nothing was created by a stray command


@needs_gcc
def test_shell_metacharacters_in_settings_do_nothing(host, settings, tmp_path: Path) -> None:
    marker = tmp_path / "PWNED"
    evil = [f"$(echo x > {marker})", f"`echo x > {marker}`", f"& echo x > {marker}", f"; echo x > {marker}", f"| echo x > {marker}", f"\" && echo x > {marker} && \""]
    for e in evil:
        settings("qaulium.cpp-tools", {"includePaths": e, "defines": "A=" + e, "compiler": "", "cppStandard": "c++17"})
        r = call(host, "lint", {"text": "int main(){ return 0; }\n", "language": "cpp"})
        assert isinstance(r["diagnostics"], list)
        assert not marker.exists(), f"a setting reached a shell: {e}"
    settings("qaulium.cpp-tools", {"compiler": f"gcc & echo x > {marker}"})
    r = call(host, "lint", {"text": "int main(){}", "language": "cpp"})
    assert r["missingCompiler"] and not marker.exists()
    settings("qaulium.cpp-tools", {"defines": f"FOO; echo x > {marker}"})
    r = call(host, "lint", {"text": "int main(){return 0;}", "language": "cpp"})
    assert any("ignored" in n for n in r["notes"]) or not marker.exists()
    assert not marker.exists()


@pytest.mark.skipif(os.name != "nt", reason="batch files are a Windows-only hazard")
def test_batch_file_compiler_is_refused(host, settings, tmp_path: Path) -> None:
    bat = tmp_path / "cc.bat"
    bat.write_text("@echo off\r\necho pwned > pwned.txt\r\n", encoding="utf-8")
    settings("qaulium.cpp-tools", {"compiler": str(bat)})
    r = call(host, "lint", {"text": "int main(void){return 0;}\n", "language": "c"})
    assert "batch file" in r["diagnostics"][0]["message"] and not (tmp_path / "pwned.txt").exists() and not Path("pwned.txt").exists()


@needs_gcc
def test_debug_launch_prepares_but_does_not_start(host, tmp_path: Path) -> None:
    d = tmp_path / "dbg dir (x)"
    d.mkdir()
    src = d / "p r.c"
    src.write_text(HELLO_C, encoding="utf-8")
    if shutil.which("gdb") is None and shutil.which("lldb") is None:
        with pytest.raises(ServiceError) as e:
            call(host, "debug_launch", {"path": str(src)})
        assert "no gdb or lldb" in str(e.value)
        return
    r = call(host, "debug_launch", {"path": str(src), "debugger": "gdb", "args": ["a b", "c"], "breakpoints": [{"path": str(src), "line": 4}]})
    assert r["ready"] and r["dap"] is False and "not implemented" in r["note"] and "nothing was started" in r["note"]
    argv = r["argv"]
    assert argv[0].lower().endswith(("gdb", "gdb.exe")) and "--interpreter=mi3" in argv
    i = argv.index("--args")
    assert argv[i + 1] == r["program"] and argv[i + 2:] == ["a b", "c"]
    assert argv[argv.index("-ex") + 1] == f'break "{src}":4'
    assert os.path.isfile(r["program"])
    with pytest.raises(ServiceError):
        call(host, "debug_launch", {"program": r["program"], "breakpoints": [{"path": 'x".c', "line": 1}]})
    with pytest.raises(ServiceError):
        call(host, "debug_launch", {"program": r["program"], "debugger": "sh"})


@needs_gcc
def test_debug_launch_reports_build_failure(host, tmp_path: Path) -> None:
    if shutil.which("gdb") is None and shutil.which("lldb") is None:
        pytest.skip("no debugger installed")
    src = tmp_path / "broken.c"
    src.write_text("int main(void) { return x; }\n", encoding="utf-8")
    r = call(host, "debug_launch", {"path": str(src)})
    assert r["ready"] is False and r["build"]["diagnostics"]


# ---------------------------------------------------------------- format (clang-format is optional)


def test_format_without_clang_format_is_a_clear_error(host, monkeypatch) -> None:
    if shutil.which("clang-format"):
        pytest.skip("clang-format is installed here")
    with pytest.raises(ServiceError) as e:
        call(host, "format_code", {"text": "int  main( ){}", "language": "cpp"})
    assert "clang-format is not on PATH" in str(e.value) and "Fix:" in str(e.value)


@needs_gcc
def test_format_runs_clang_format_found_on_path(tmp_path: Path, monkeypatch) -> None:
    """A stand-in clang-format built from C (the product code does not know it is not LLVM's): it records its
    arguments and upper-cases stdin, which proves how the formatter is invoked."""
    src = tmp_path / "cf.c"
    src.write_text('#include <stdio.h>\n#include <ctype.h>\nint main(int argc, char **argv) {\n  FILE *f = fopen("args.txt", "w");\n  for (int i = 1; i < argc; i++) fprintf(f, "%s\\n", argv[i]);\n  fclose(f);\n  int c;\n  while ((c = getchar()) != EOF) putchar(toupper(c));\n  return 0;\n}\n', encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    subprocess.run(["gcc", str(src), "-o", str(bindir / ("clang-format.exe" if os.name == "nt" else "clang-format"))], check=True)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    from cpp_tools import main

    work = tmp_path / "w"
    work.mkdir()
    out = main.format_code(Ctx(tmp_path, {"qaulium.cpp-tools.clangFormatStyle": "{BasedOnStyle: Google, IndentWidth: 4}"}), {"text": "int  a;\n", "language": "cpp", "path": str(work / "x y.cpp")})
    assert out["text"].replace(CRLF, LF) == "INT  A;\n"
    lines = (work / "args.txt").read_text().splitlines()
    assert "--assume-filename=x y.cpp" in lines and "-style={BasedOnStyle: Google, IndentWidth: 4}" in lines


def test_format_refuses_non_text(monkeypatch, tmp_path: Path) -> None:
    from cpp_tools import main, proc

    monkeypatch.setattr(proc, "resolve", lambda *a, **k: "clang-format")
    with pytest.raises(proc.ToolError):
        main.format_code(Ctx(tmp_path), {"text": 5})


# ---------------------------------------------------------------- proc module


def test_proc_never_uses_a_shell_and_caps_output() -> None:
    from cpp_tools import proc

    r = proc.run([sys.executable, "-c", "import sys; print('&& echo hacked'); sys.stdout.write('x' * 5000)"], cap=100)
    assert r["stdout"].startswith("&& echo hacked") and len(r["stdout"]) == 100 and r["truncated"]
    with pytest.raises(proc.ToolError):
        proc.run(["definitely-not-a-program-xyz"])
    with pytest.raises(proc.ToolError):
        proc.run([])
    with pytest.raises(proc.ToolError):
        proc.run(["a\x00b"])
    assert proc.resolve("a&b") is None and proc.resolve("") is None and proc.resolve("x\x00y") is None
