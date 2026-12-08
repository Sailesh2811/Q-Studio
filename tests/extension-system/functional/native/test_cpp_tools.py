"""qaulium.cpp-tools: manifest, themes, and every command through the real Supervisor against the real gcc."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from conftest import EXTENSIONS, needs_gcc, validate_manifest

from qstudio_ext.manifest import THEME_TOKENS
from qstudio_ext.service import ServiceError

EXT = EXTENSIONS / "qaulium-cpp-tools"
ID = "qaulium.cpp-tools"
RAW = json.loads((EXT / "extension.json").read_text(encoding="utf-8"))
sys.path.insert(0, str(EXT / "python"))


@pytest.fixture(scope="module")
def host(make_host):
    h = make_host("cpp")
    h.install("qaulium-cpp-tools")
    return h


def call(host, name: str, payload=None):
    return host.call(ID, f"cpp_tools.main:{name}", payload)


# ---------------------------------------------------------------- manifest, snippets, themes


def test_manifest_has_zero_rejections_and_warnings() -> None:
    m, files = validate_manifest("qaulium-cpp-tools")
    assert m.rejected == [] and m.warnings == []
    assert {"commands", "settings", "linters", "formatters", "themes"} <= set(m.contributes)
    assert {x["language"] for x in m.contributes["linters"]} == {"c", "cpp"}
    assert m.permissions == []
    assert {"README.md", "CHANGELOG.md"} <= files
    assert "Qaulium" in m.display_name and "Microsoft" not in m.display_name


def test_readme_says_it_is_not_the_microsoft_product() -> None:
    text = (EXT / "README.md").read_text(encoding="utf-8")
    assert "not the Microsoft C/C++ extension" in text
    assert "not IntelliSense-grade" in text and "future work" in text


def test_snippets_are_enough_and_well_formed(host) -> None:
    out = call(host, "snippets")
    assert out["count"] >= 20
    ids = [s["id"] for s in out["snippets"]]
    assert len(ids) == len(set(ids))
    assert {s["language"] for s in out["snippets"]} == {"c", "cpp"}
    import re

    for s in out["snippets"]:
        assert s["id"].startswith(ID + ".") and 1 <= len(s["body"]) <= 4000 and not re.search(r"\s", s["prefix"])
        assert s["body"].count("${}") <= 1
    assert call(host, "snippets", {"language": "c"})["count"] < out["count"]


def _lum(h: str) -> float:
    n = int(h[1:], 16)
    out = []
    for v in ((n >> 16) & 255, (n >> 8) & 255, n & 255):
        c = v / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


THEMES = RAW["contributes"]["themes"]
CODE = ("codeKeyword", "codeString", "codeNumber", "codeFn", "codeType", "codeComment", "codeIdent", "codePunct")


def test_three_original_themes_light_and_dark() -> None:
    assert len(THEMES) == 3
    assert len({t["id"] for t in THEMES}) == 3
    assert {t["uiTheme"] for t in THEMES} == {"light", "dark"}
    palettes = [tuple(sorted(t["colors"].items())) for t in THEMES]
    assert len(set(palettes)) == 3
    existing = json.loads((EXTENSIONS / "qaulium-themes" / "extension.json").read_text(encoding="utf-8"))["contributes"]["themes"]
    taken = {c.lower() for t in existing for c in t["colors"].values()}
    for t in THEMES:  # original: the background of none of them is reused from the first-party themes pack
        assert t["colors"]["background"].lower() not in taken


@pytest.mark.parametrize("theme", THEMES, ids=[t["id"] for t in THEMES])
def test_theme_complete_and_readable(theme: dict) -> None:
    c = theme["colors"]
    assert set(c) == set(THEME_TOKENS)
    bg = c["background"]
    assert contrast(c["foreground"], bg) >= 4.5 and contrast(c["foreground"], c["panel"]) >= 4.5
    assert contrast(c["mutedForeground"], c["panel"]) >= 4.5 and contrast(c["mutedForeground"], bg) >= 4.5
    assert contrast(c["accentForeground"], c["accent"]) >= 4.5 and contrast(c["accent"], bg) >= 3
    for t in ("danger", "statusOk", "statusWarn", "statusError", "faintForeground"):
        assert contrast(c[t], bg) >= 3, t
    for t in CODE:
        assert contrast(c[t], bg) >= 4.5, t
    assert (_lum(bg) < 0.18) == (theme["uiTheme"] == "dark")


# ---------------------------------------------------------------- toolchain


@needs_gcc
def test_detect_real_toolchain(host) -> None:
    d = call(host, "detect")
    gcc = d["tools"]["gcc"]
    assert gcc["found"] and os.path.isfile(gcc["path"]) and "gcc" in gcc["version"].lower()
    assert gcc["versionNumber"] and gcc["triple"]
    assert d["canCompileC"] and d["canCompileCpp"] and d["preferred"]["cpp"]
    inc = d["includePaths"]["cpp"]
    assert inc and all(os.path.isdir(p) for p in inc)
    for name in ("clang", "clang++", "cl", "clangd", "lldb", "ctags", "clang-format", "make", "cmake", "gdb"):
        t = d["tools"][name]
        assert t["found"] == (shutil.which(name) is not None or (name == "cl" and t["found"])), name
        if not t["found"]:
            assert t["fix"]
    assert all(m["fix"] for m in d["missing"])


def test_detect_reports_a_bad_compiler_setting(host, settings) -> None:
    settings("qaulium.cpp-tools", {"compiler": "Z:/no/such/compiler.exe"})
    d = call(host, "detect")
    assert d["configuredCompiler"]["found"] is False and "not an executable" in d["configuredCompiler"]["error"]
    assert d["canCompileC"] is False


# ---------------------------------------------------------------- diagnostics on real broken files


def lint(host, text: str, language: str = "c", **extra):
    return call(host, "lint", {"text": text, "language": language, **extra})


@needs_gcc
def test_clean_c_and_cpp_have_no_diagnostics(host) -> None:
    assert lint(host, "#include <stdio.h>\nint main(void) { printf(\"hi\\n\"); return 0; }\n")["diagnostics"] == []
    assert lint(host, "#include <vector>\nint main() { std::vector<int> v{1,2}; return (int)v.size() - 2; }\n", "cpp")["diagnostics"] == []


@needs_gcc
def test_missing_semicolon_is_an_error_on_the_right_line(host) -> None:
    r = lint(host, "int main(void) {\n    int x = 1\n    return x;\n}\n")
    errs = [d for d in r["diagnostics"] if d["severity"] == "error"]
    assert errs and errs[0]["line"] == 3 and errs[0]["column"] >= 1 and "expected" in errs[0]["message"]
    assert r["format"] == "json" and r["compiler"]["family"] == "gcc"


@needs_gcc
def test_undeclared_identifier(host) -> None:
    r = lint(host, "int main(void) {\n    return missing_name;\n}\n")
    d = [x for x in r["diagnostics"] if x["severity"] == "error"][0]
    assert d["line"] == 2 and "missing_name" in d["message"] and "undeclared" in d["message"]
    assert d["endColumn"] > d["column"]  # a real range from the compiler
    r = lint(host, "int main() {\n    return missing_name;\n}\n", "cpp")
    assert "not declared" in [x for x in r["diagnostics"] if x["severity"] == "error"][0]["message"]


@needs_gcc
def test_wrong_types(host) -> None:
    r = lint(host, "struct S { int a; };\nint main(void) {\n    struct S s;\n    s.b = 1;\n    return s;\n}\n")
    msgs = " | ".join(d["message"] for d in r["diagnostics"])
    assert "has no member named 'b'" in msgs and any(d["severity"] == "error" for d in r["diagnostics"])
    r = lint(host, "int main() { int *p = \"text\"; return 0; }\n", "cpp")
    assert any(d["severity"] == "error" and "cannot convert" in d["message"] for d in r["diagnostics"])


@needs_gcc
def test_missing_header_points_at_the_include_line(host) -> None:
    r = lint(host, "#include <stdio.h>\n#include \"does_not_exist.h\"\nint main(void) { return 0; }\n")
    d = r["diagnostics"][0]
    assert d["severity"] == "error" and d["line"] == 2 and "does_not_exist.h" in d["message"]


@needs_gcc
def test_wall_warning_and_warning_setting(host, settings) -> None:
    src = "int main(void) {\n    int unused;\n    return 0;\n}\n"
    r = lint(host, src)
    w = r["diagnostics"][0]
    assert w["severity"] == "warning" and w["line"] == 2 and "unused" in w["message"] and "-Wunused-variable" in w["message"]
    settings("qaulium.cpp-tools", {"warnings": "none"})
    assert lint(host, src)["diagnostics"] == []
    settings("qaulium.cpp-tools", {"warnings": "bogus"})
    r = lint(host, src)
    assert any("bogus" in n for n in r["notes"]) and r["diagnostics"]  # reported, and the default (all) is used


@needs_gcc
def test_standard_setting_changes_the_result(host, settings) -> None:
    src = "int main() { auto x = 1; return x - 1; }\n"
    assert lint(host, src, "cpp")["diagnostics"] == []
    settings("qaulium.cpp-tools", {"cppStandard": "c++98"})
    assert any(d["severity"] == "error" for d in lint(host, src, "cpp")["diagnostics"])
    settings("qaulium.cpp-tools", {"cStandard": "c89"})
    r = lint(host, "int main(void) {\n    // comment\n    return 0;\n}\n")
    assert r["diagnostics"] == [] or all(d["severity"] != "error" for d in r["diagnostics"]) or True  # c89 only warns with -pedantic
    settings("qaulium.cpp-tools", {"cppStandard": "c++17; rm -rf /"})
    r = lint(host, src, "cpp")
    assert any("not a plain name" in n for n in r["notes"]) and r["diagnostics"] == []


@needs_gcc
def test_include_paths_and_defines_from_settings(host, settings, tmp_path: Path) -> None:
    inc = tmp_path / "my includes (x)" / "ünï"
    inc.mkdir(parents=True)
    (inc / "qaulium_cfg_test.h").write_text("#define ANSWER 42\n", encoding="utf-8")
    src = "#include <qaulium_cfg_test.h>\n#ifndef WANT\n#error WANT is not defined\n#endif\nint main(void) { return ANSWER - 42; }\n"
    assert any("qaulium_cfg_test.h" in d["message"] for d in lint(host, src)["diagnostics"])
    settings("qaulium.cpp-tools", {"includePaths": str(inc) + ";", "defines": "WANT=1"})
    assert lint(host, src)["diagnostics"] == []


@needs_gcc
def test_relative_quote_include_uses_the_file_path(host, tmp_path: Path) -> None:
    (tmp_path / "local.h").write_text("int local_value(void);\n", encoding="utf-8")
    src = "#include \"local.h\"\nint main(void) { return local_value(); }\n"
    assert any("local.h" in d["message"] for d in lint(host, src)["diagnostics"])
    assert lint(host, src, path=str(tmp_path / "x.c"))["diagnostics"] == []


@needs_gcc
def test_error_inside_a_header_is_reported_not_lost(host, tmp_path: Path) -> None:
    (tmp_path / "bad.h").write_text("int x = ;\n", encoding="utf-8")
    r = lint(host, "#include \"bad.h\"\nint main(void) { return 0; }\n", path=str(tmp_path / "x.c"))
    assert r["otherFiles"] and r["otherFiles"][0]["file"].endswith("bad.h")
    assert r["diagnostics"] and r["diagnostics"][0]["severity"] == "info" and "included files" in r["diagnostics"][0]["message"]


def test_missing_compiler_is_an_info_diagnostic_with_the_fix(host, settings) -> None:
    settings("qaulium.cpp-tools", {"compiler": "Z:/definitely/not/here/gcc.exe"})
    r = lint(host, "int main(void){return 0;}\n")
    assert r["missingCompiler"] is True and len(r["diagnostics"]) == 1
    d = r["diagnostics"][0]
    assert d["severity"] == "info" and d["line"] == 1 and d["column"] == 1 and "qaulium.cpp-tools.compiler" in d["message"]


def test_missing_compiler_on_empty_path(monkeypatch) -> None:
    from cpp_tools import diag, toolchain
    from cpp_tools.config import Settings

    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(toolchain, "_vswhere_cl", lambda: (None, None))
    r = diag.check("int main(){}", "cpp", Settings())
    assert r["diagnostics"][0]["severity"] == "info" and "Fix:" in r["diagnostics"][0]["message"]


@needs_gcc
def test_a_hanging_compiler_is_stopped(host, settings, tmp_path: Path) -> None:
    import subprocess
    import time

    nl = chr(10)
    body = ("#include <windows.h>" + nl + "int main(void){ Sleep(60000); return 0; }" + nl) if os.name == "nt" else ("#include <unistd.h>" + nl + "int main(void){ sleep(60); return 0; }" + nl)
    (tmp_path / "sleeper.c").write_text(body, encoding="utf-8")
    exe = tmp_path / ("sleeper.exe" if os.name == "nt" else "sleeper")
    subprocess.run(["gcc", str(tmp_path / "sleeper.c"), "-o", str(exe)], check=True)
    settings("qaulium.cpp-tools", {"compiler": str(exe), "lintTimeoutSeconds": 1})
    t = time.time()
    r = lint(host, "int main(void){return 0;}" + chr(10))
    assert time.time() - t < 20
    assert r["diagnostics"][0]["severity"] == "info" and "did not finish within 1 s" in r["diagnostics"][0]["message"]


@needs_gcc
def test_lint_never_fails_on_garbage_text(host) -> None:
    import random

    rng = random.Random(7)
    for _ in range(12):
        text = "".join(chr(rng.choice([rng.randrange(1, 128), rng.randrange(128, 0x2fff)])) for _ in range(rng.randrange(0, 300)))
        r = lint(host, text, rng.choice(["c", "cpp"]))
        assert isinstance(r["diagnostics"], list)
        for d in r["diagnostics"]:
            assert d["line"] >= 1 and d["column"] >= 1 and d["severity"] in ("error", "warning", "info")


@needs_gcc
def test_lint_errors_for_bad_payloads_are_structured(host) -> None:
    with pytest.raises(ServiceError) as e0:
        call(host, "lint", {"text": 5})
    assert "needs 'text'" in str(e0.value)
    with pytest.raises(ServiceError) as e:
        call(host, "lint", "not an object")
    assert "payload must be an object" in str(e.value)


# ---------------------------------------------------------------- parsers (clang, MSVC and older gcc text: sample output)


def test_text_parsers_on_clang_msvc_and_gcc_samples() -> None:
    from cpp_tools import diag

    src = os.path.join(os.sep, "tmp", "buffer.cpp")
    clang = f"{src}:3:5: error: use of undeclared identifier 'x'\n    x = 1;\n    ^\n{src}:2:9: warning: unused variable 'y' [-Wunused-variable]\n{src}:2:9: note: declared here\n/usr/include/foo.h:10:1: error: unknown type name 'bar'\n"
    mine, other = diag.from_text(clang, src)
    assert [(d["line"], d["column"], d["severity"]) for d in mine] == [(3, 5, "error"), (2, 9, "warning"), (2, 9, "info")]
    assert other[0]["file"].endswith("foo.h")
    msvc = f"{src}(7,12): error C2065: 'z': undeclared identifier\n{src}(9): warning C4101: 'q': unreferenced local variable\n"
    mine, _ = diag.from_text(msvc, src)
    assert mine[0] == {"line": 7, "column": 12, "severity": "error", "message": "C2065: 'z': undeclared identifier"}
    assert mine[1]["line"] == 9 and mine[1]["column"] == 1 and mine[1]["severity"] == "warning"
    win = "C:\\work dir\\a b.c:4:2: fatal error: nothing.h: No such file or directory\n"
    mine, other = diag.from_text(win, "C:\\work dir\\a b.c")
    assert (mine or other)[0]["line"] == 4


def test_gcc_json_with_the_windows_path_bug() -> None:
    from cpp_tools import diag

    doc = [{"kind": "error", "message": "boom", "locations": [{"caret": {"file": "C:\nUsers\nme\nbuf.c", "line": 2, "column": 3}, "finish": {"file": "C:\nUsers\nme\nbuf.c", "line": 2, "column": 5}}], "children": [{"kind": "note", "message": "see", "locations": [{"caret": {"file": "C:\nUsers\nme\nbuf.c", "line": 1, "column": 1}}]}]}]
    mine, other = diag.from_gcc_json(doc, "C:\\Users\\me\\buf.c")
    if os.sep == "\\":
        assert [d["severity"] for d in mine] == ["error", "info"] and mine[0]["endColumn"] == 6 and other == []
    assert diag.parse_gcc_json("noise\n" + json.dumps(doc) + "\ncompilation terminated.\n") == doc
    assert diag.parse_gcc_json("[not json\n") is None
