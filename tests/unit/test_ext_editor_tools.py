"""extensions/qaulium-editor-tools: manifest, snippets, formatters, linters, and one real install and call."""

from __future__ import annotations

import ast
import json
import random
import re
import sys
import time
import warnings
from pathlib import Path

import pytest
from extkit import signing  # noqa: F401

from qstudio_ext import package
from qstudio_ext.manifest import parse
from qstudio_ext.service import Supervisor
from qstudio_ext.store import Activation, Store

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extensions" / "qaulium-editor-tools"
sys.path.insert(0, str(EXT / "python"))

from editor_tools import fmt_markdown, fmt_python, fmt_qasm, lint_python, lint_qasm  # noqa: E402

RAW = json.loads((EXT / "extension.json").read_text(encoding="utf-8"))


def _dump(src: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.dump(ast.parse(src))


# ---------------------------------------------------------------- manifest


def test_manifest_is_clean() -> None:
    files = {p.relative_to(EXT).as_posix() for p in EXT.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    m = parse(RAW, files=files)
    assert m.rejected == [] and m.warnings == []
    assert {"snippets", "formatters", "linters", "commands"} <= set(m.contributes)
    assert m.permissions == []
    assert len(m.contributes["snippets"]) >= 20
    assert {s["language"] for s in m.contributes["snippets"]} == {"python", "qasm", "markdown"}
    assert {"README.md", "CHANGELOG.md"} <= files


# ---------------------------------------------------------------- snippets

_FIELD = re.compile(r"\$\{(?:(\d+)(?::([^{}]*))?)?\}")


def _snippets() -> list[dict]:
    return RAW["contributes"]["snippets"]


@pytest.mark.parametrize("snip", _snippets(), ids=lambda s: s["id"])
def test_snippet_template_is_valid_codemirror_syntax(snip: dict) -> None:
    body = snip["body"]
    assert 1 <= len(body) <= 4000
    stripped = _FIELD.sub("", body)
    assert "${" not in stripped and "#{" not in stripped, "stray or nested template field"
    fields = [m for m in _FIELD.finditer(body)]
    numbered = {int(m.group(1)) for m in fields if m.group(1)}
    if numbered:
        assert numbered == set(range(1, max(numbered) + 1)), "field numbers must be contiguous from 1"
    # a number used more than once is defined (with a default) exactly once
    for n in numbered:
        defs = [m for m in fields if m.group(1) == str(n) and m.group(2) is not None]
        assert len(defs) == 1, f"field {n} needs exactly one default"
    assert body.count("${}") <= 1 and (body.endswith("${}") or "${}" not in body)


def _render(body: str) -> str:
    defaults = {m.group(1): m.group(2) for m in _FIELD.finditer(body) if m.group(1) and m.group(2) is not None}
    return _FIELD.sub(lambda m: m.group(2) if m.group(2) is not None else defaults.get(m.group(1), ""), body)


@pytest.mark.parametrize("snip", [s for s in _snippets() if s["language"] == "python"], ids=lambda s: s["id"])
def test_python_snippets_are_valid_python_once_filled(snip: dict) -> None:
    ast.parse(_render(snip["body"]))


@pytest.mark.parametrize("snip", [s for s in _snippets() if s["id"].endswith(("qasm-header", "qasm-bell"))], ids=lambda s: s["id"])
def test_complete_qasm_snippets_lint_clean(snip: dict) -> None:
    assert [d for d in lint_qasm.lint_text(_render(snip["body"])) if d["severity"] != "info"] == []


# ---------------------------------------------------------------- python formatter

ADVERSARIAL = [
    "",
    "\n",
    "   \n\t\n",
    "x = 1",
    "x = 1   \r\ny = 2\t\r\n",
    "x = 1\ry = 2\r",
    "def f():\n\treturn 1\n",
    "def f():\n\tif x:\n\t\treturn 1  \n\treturn 2\n",
    "def f():\n    if x:\n\treturn 1\n",  # mixed: must stay put
    's = """a \t\n\tb   \n"""   \nx = 1\n',
    "s = '''tab\there   \n\n\n\n\nstill string'''\n",
    "x = 'a\tb'\t\n",
    "x = 1 + \\\n    2   \ny = 3\n",
    "s = 'a' \\\n    'b'\n",
    'x = f"{a!r:>{w}} \\t {b}  "  \n',
    "x = f'''{\n    a\n}   \n\t'''\n",
    "x = f\"{'a'}\\n{{literal}}\"\n",
    "a = 1\n\n\n\n\n\nb = 2\n\n\n\n",
    "class A:\n\n\n\n    x = 1\n\n\n\n\n    def f(self):\n        pass\n",
    "x = [\n\t1,\n\t2,\n]\n",
    "x = (1,\t2)   # comment\t\n",
    "if True:\n    x = '''\n   \n'''\n",
    "def f(:\n  x   \n",  # not valid: only endings change
    "x = 'unterminated\n",
    "\x00\n",
    "x = 1\n\ud800\n",  # lone surrogate (what a bad decode leaves)
    "é = 'ünïcödé'   \n",
    "print('a')\x0c\nprint('b')\n",
    "x = 1;  y = 2   \n",
    "async def f():\n\tawait g()\n",
    "match x:\n\tcase 1:\n\t\tpass\n",
    "# only a comment   ",
    "x = 1\n# trailing blank lines follow\n\n\n\n",
    'x = """\nline\n"""\t\n',
]


@pytest.mark.parametrize("src", ADVERSARIAL, ids=lambda s: repr(s)[:40])
def test_python_formatter_is_idempotent_and_preserves_the_ast(src: str) -> None:
    once = fmt_python.format_text(src)
    assert fmt_python.format_text(once) == once
    assert "\r" not in once
    if _try_dump(src) is not None:
        assert _dump(once) == _dump(src)
    assert once == "" or once.endswith("\n")


def _try_dump(src: str) -> str | None:
    try:
        return _dump(src)
    except Exception:
        return None


def test_python_formatter_specific_results() -> None:
    assert fmt_python.format_text("x = 1   \r\ny = 2") == "x = 1\ny = 2\n"
    assert fmt_python.format_text("def f():\n\treturn 1\n") == "def f():\n    return 1\n"
    assert fmt_python.format_text("a = 1\n\n\n\n\nb = 2\n") == "a = 1\n\n\nb = 2\n"
    assert fmt_python.format_text("   \n") == ""
    # whitespace inside a string is the program's data
    keep = "s = '''a  \n\tb  '''\n"
    assert fmt_python.format_text(keep) == keep
    # mixed indentation is left alone rather than guessed at
    mixed = "if x:\n    a = 1\nif y:\n\tb = 2\n"
    assert "\t" in fmt_python.format_text(mixed)


def _corpus_sources() -> list[str]:
    out = [_snippet_py for _snippet_py in (_render(s["body"]) for s in _snippets() if s["language"] == "python")]
    for p in sorted((ROOT / "extensions").glob("*/python/**/*.py"))[:12]:
        out.append(p.read_text(encoding="utf-8"))
    out.append(Path(fmt_python.__file__).read_text(encoding="utf-8"))
    return out


def _scramble(src: str, rng: random.Random) -> str:
    out = []
    for line in src.split("\n"):
        r = rng.random()
        if r < 0.2:
            line += " " * rng.randint(1, 3) + ("\t" if rng.random() < 0.3 else "")
        if r > 0.9:
            out.append("")
            out.append("   ")
            out.append("")
        out.append(line)
    sep = rng.choice(["\n", "\r\n", "\r"])
    return sep.join(out) + rng.choice(["", "\n\n\n", "   \n"])


def test_python_formatter_property_on_real_and_scrambled_sources() -> None:
    rng = random.Random(7)
    sources = _corpus_sources()
    for src in sources:
        for _ in range(4):
            s = _scramble(src, rng)
            once = fmt_python.format_text(s)
            assert fmt_python.format_text(once) == once
            if _try_dump(s) is not None:
                assert _dump(once) == _dump(s)
                assert once == "" or (once.endswith("\n") and not once.endswith("\n\n"))
                assert "\n\n\n\n" not in once or "'''" in once or '"""' in once


def test_python_formatter_on_random_garbage_never_raises_and_is_idempotent() -> None:
    rng = random.Random(1)
    alphabet = list("ab \t\n\r'\"\\(){}[]:#=.,0\x00\x0c") + ["é", "\ud800", "'''", '"""', "f'", "def ", "    "]
    for _ in range(300):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 80)))
        once = fmt_python.format_text(s)
        assert fmt_python.format_text(once) == once
        if _try_dump(s) is not None:
            assert _dump(once) == _dump(s)


# ---------------------------------------------------------------- qasm formatter

QASM_MESSY = """OPENQASM 3.0;include "stdgates.inc";
// registers
qubit[3] q;bit[3] c;


gate bell a,b {
h a;cx a ,b;  // entangle
}
for int i in [0:2] {
h q[i];
if (c[0]==1) {
x q[1];
} else {
z q[1];
}
}
array[int[8], 2] arr = {1,2};
/* block
   comment */
cx q[0],q[1] ;
c=measure q;
"""


def test_qasm_formatter_layout_and_idempotence() -> None:
    out = fmt_qasm.format_text(QASM_MESSY)
    assert fmt_qasm.format_text(out) == out
    lines = out.split("\n")
    assert "qubit[3] q;" in lines and "bit[3] c;" in lines
    assert "gate bell a, b {" in lines and "    cx a, b;  // entangle" in lines
    assert "    h q[i];" in lines and "    } else {" in lines
    assert "array[int[8], 2] arr = {1, 2};" in lines
    assert "// registers" in lines and "/* block" in lines and "   comment */" in lines
    assert out.endswith(";\n") and "\n\n\n" not in out


def _qasm_tokens(src: str) -> list[str]:
    """Everything but whitespace: formatting must not add, drop or reorder a character."""
    return list(re.sub(r"\s+", "", src))


def test_qasm_formatter_changes_only_whitespace() -> None:
    assert _qasm_tokens(fmt_qasm.format_text(QASM_MESSY)) == _qasm_tokens(QASM_MESSY)


@pytest.mark.parametrize("src", ["", "\n\n", "h q[0]", "}", "{{{", "/* open", '"open string', "x ;;;; y", "a,,b", "\r\nh q;\r\n", "@ann\nh q;", "#pragma x\nh q;\n"], ids=repr)
def test_qasm_formatter_edge_inputs(src: str) -> None:
    once = fmt_qasm.format_text(src)
    assert fmt_qasm.format_text(once) == once
    assert "\r" not in once


def test_qasm_formatter_random_garbage_idempotent() -> None:
    rng = random.Random(3)
    alphabet = list("qh0[]{};,/*\"\n \t(){} =@-") + ["//", "/*", "*/", "else", "gate "]
    for _ in range(400):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
        once = fmt_qasm.format_text(s)
        assert fmt_qasm.format_text(once) == once, repr(s)


# ---------------------------------------------------------------- markdown formatter

MD_MESSY = "\n".join([
    "# Title",
    "Some text" + " " * 3,
    "second line" + " " * 2,
    "- item one",
    "- item two",
    "## Section",
    "1. first",
    "2. second",
    "```python",
    "x = 1" + " " * 3,
    "## not a heading",
    "```",
    "text after",
    "",
    "",
    "too many blanks" + " " * 3,
    "",
])


def test_markdown_formatter() -> None:
    out = fmt_markdown.format_text(MD_MESSY)
    assert fmt_markdown.format_text(out) == out
    lines = out.split("\n")
    assert lines[0] == "# Title" and lines[1] == ""
    assert "Some text  " in lines  # three trailing spaces become one hard break
    assert "second line" in lines  # a hard break before a list is meaningless and is dropped
    assert "x = 1   " in lines and "## not a heading" in lines  # fenced code is verbatim
    assert lines[lines.index("- item one") - 1] == ""
    assert lines[lines.index("## Section") - 1] == "" and lines[lines.index("## Section") + 1] == ""
    assert out.endswith("blanks\n") and "\n\n\n" not in out
    assert fmt_markdown.format_text("a\r\nb  \r\nc") == "a\nb  \nc\n" or fmt_markdown.format_text("a\r\nb  \r\nc") == "a\nb  \nc\n"
    assert fmt_markdown.format_text("") == "" and fmt_markdown.format_text("\n \n") == ""
    assert fmt_markdown.format_text("---\ntitle: x   \n---\n# H\n") == "---\ntitle: x   \n---\n\n# H\n"
    assert fmt_markdown.format_text("* * *\ntext\n") == "* * *\ntext\n"  # a rule, not a list


def test_markdown_formatter_random_idempotent() -> None:
    rng = random.Random(5)
    parts = ["# h", "## h2", "- a", "1. b", "text", "text  ", "```", "~~~", "", "   ", "* * *", "---", "\t- x", "  cont", "> q", "|a|b|"]
    for _ in range(500):
        s = "\n".join(rng.choice(parts) for _ in range(rng.randint(0, 14)))
        once = fmt_markdown.format_text(s)
        assert fmt_markdown.format_text(once) == once, repr(s)


# ---------------------------------------------------------------- python linter


def _msgs(ds: list[dict]) -> list[tuple[int, int, str, str]]:
    return [(d["line"], d["column"], d["severity"], d["message"]) for d in ds]


def _valid(ds: list[dict]) -> None:
    for d in ds:
        assert d["line"] >= 1 and d["column"] >= 1
        assert d["severity"] in ("error", "warning", "info") and isinstance(d["message"], str) and d["message"]
        if "endLine" in d or "endColumn" in d:
            assert d["endLine"] >= 1 and d["endColumn"] >= 1


def test_python_lint_clean_code_has_no_findings() -> None:
    assert lint_python.lint_text("import os\n\nprint(os.getcwd())\n") == []
    assert lint_python.lint_text("") == []


def test_python_lint_syntax_error_position() -> None:
    ds = lint_python.lint_text("x = 1\ndef f(:\n    pass\n")
    errs = [d for d in ds if d["severity"] == "error"]
    assert len(errs) == 1 and errs[0]["line"] == 2 and errs[0]["column"] == 7
    ds = lint_python.lint_text("if True:\nx = 1\n")
    assert [d for d in ds if d["severity"] == "error"][0]["line"] == 2


def test_python_lint_whitespace_findings() -> None:
    ds = lint_python.lint_text("x = 1   \nif x:\n \ty = 2\n")
    got = _msgs(ds)
    assert (1, 6, "info", "trailing whitespace") in got
    assert any(sev == "warning" and "mixed tabs and spaces" in m for _l, _c, sev, m in got)
    ds = lint_python.lint_text("if x:\n    a = 1\nif y:\n\tb = 2\n")
    assert any("indented with tabs" in d["message"] for d in ds)
    # whitespace inside a triple-quoted string is data, not a finding
    assert lint_python.lint_text("s = '''a   \n  b   '''\n") == []


def test_python_lint_unused_imports() -> None:
    src = "import os\nimport sys as system\nfrom a import b, c\nimport x.y\nprint(c)\n"
    got = {d["message"]: (d["line"], d["column"]) for d in lint_python.lint_text(src)}
    assert got["'os' is imported but never used"] == (1, 8)
    assert got["'system' is imported but never used"] == (2, 8)
    assert got["'b' is imported but never used"] == (3, 15)
    assert got["'x' is imported but never used"] == (4, 8)
    assert not any("'c'" in m for m in got)
    # no false alarms
    for ok in (
        "from __future__ import annotations\n",
        "from m import *\n",
        "import a as a\n",
        "import os  # noqa\n",
        "try:\n    import fast\nexcept ImportError:\n    fast = None\n",
        "import numpy as np\nx: 'np.ndarray' = 1\n",
        "import os.path\nos.path.join('a')\n",
        "import a\n__all__ = ['a']\n",
    ):
        assert [d for d in lint_python.lint_text(ok) if "never used" in d["message"]] == [], ok
    # a unicode line keeps character columns
    got = lint_python.lint_text("é = 'ü'; import os\n")
    assert [d["column"] for d in got if "never used" in d["message"]] == [17]


def test_python_lint_fuzz_never_raises() -> None:
    rng = random.Random(11)
    for _ in range(300):
        raw = bytes(rng.randrange(256) for _ in range(rng.randint(0, 200)))
        _valid(lint_python.lint_text(raw.decode("utf-8", "replace")))
        _valid(lint_python.lint_text(raw.decode("latin-1")))
        _valid(lint_python.lint_text(raw.decode("utf-8", "surrogateescape")))
    for weird in (None, 5, b"\xff\xfe", [], {}, "\x00", "(" * 50_000, "[" * 5_000 + "]" * 5_000, "x = " + "(" * 400 + "1" + ")" * 400):
        _valid(lint_python.lint_text(weird))  # type: ignore[arg-type]


def test_python_lint_is_fast_and_capped_on_large_input() -> None:
    big = ("import os\nvalue = os.sep + 'abc'   \n" * 30_000)[:1_000_000]
    t = time.perf_counter()
    ds = lint_python.lint_text(big)
    assert time.perf_counter() - t < 8
    assert len(ds) <= lint_python.MAX_DIAGNOSTICS + 1
    _valid(ds)
    huge = "x = 1\n" * 500_000  # 3 MB
    t = time.perf_counter()
    ds = lint_python.lint_text(huge)
    assert time.perf_counter() - t < 8
    assert any(d["severity"] == "info" and "longer than" in d["message"] for d in ds)


# ---------------------------------------------------------------- qasm linter

GOOD = 'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[3] q;\nbit[3] c;\nh q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\nmeasure q -> c;\n'


def test_qasm_lint_valid_programs_are_silent() -> None:
    assert lint_qasm.lint_text(GOOD) == []
    prog = GOOD + """gate bell a, b { h a; cx a, b; }
bell q[0], q[1];
for int i in [0:2] { h q[i]; }
if (c[0] == 1) { x q[1]; } else { z q[1]; }
ctrl @ x q[0], q[1];
pow(2) @ s q[2];
reset q;
barrier q;
rx(pi / 2) q[0];
// comment h nothere[9];
/* block
   hh q[9] */
"""
    assert lint_qasm.lint_text(prog) == []
    v2 = 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[2];\ncreg c[2];\nh q[0];\ncx q[0],q[1];\nmeasure q -> c;\nif(c==1) x q[0];\n'
    assert lint_qasm.lint_text(v2) == []
    assert lint_qasm.lint_text("") == [] and lint_qasm.lint_text("  \n") == []


def test_qasm_lint_findings() -> None:
    def one(src: str) -> list[tuple[int, int, str, str]]:
        return _msgs(lint_qasm.lint_text(src))

    head = 'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[2] q;\nbit[2] c;\n'
    assert one("qubit q;\nh q;\n")[0][2:] == ("warning", "missing OPENQASM version header (for example OPENQASM 3.0;)")
    got = one(head + "h q[2];\n")
    assert got == [(5, 3, "error", "index 2 is out of range for qubit register 'q' of size 2")]
    assert one(head + "h q[-2];\n") == []
    assert one(head + "hh q[0];\n")[0][:3] == (5, 1, "error") and "unknown gate 'hh'" in one(head + "hh q[0];\n")[0][3]
    assert one(head + "h r[0];\n") == [(5, 3, "error", "'r' is not a declared qubit register")]
    assert one(head + "h c[0];\n")[0][2] == "error" and "bit register" in one(head + "h c[0];\n")[0][3]
    assert one(head + "measure q[0] -> c[5];\n")[0][3].startswith("index 5 is out of range for bit register 'c'")
    assert one(head + "measure z -> c;\n")[0][3] == "'z' is not a declared qubit register"
    got = one(head + "h q[0]\ncx q[0], q[1];\n")
    assert got == [(5, 7, "error", "missing ';' at the end of this statement")]
    assert one(head + "h q[0]")[0][3] == "missing ';' at the end of this statement"
    assert any("matching" in m for *_x, m in one(head + "}\n"))
    assert any("never closed" in m for *_x, m in one(head + "gate g a {\nh a;\n"))
    # a user gate makes the name known; formal qubits in its body are not registers
    assert one(head + "gate mine a { h a; }\nmine q[0];\n") == []
    # a non-standard include means gate names cannot be judged
    assert one('OPENQASM 3.0;\ninclude "mylib.inc";\nqubit q;\nweird q;\n') == []


def test_qasm_lint_fuzz_never_raises() -> None:
    rng = random.Random(13)
    alphabet = list("qch0123[]{};,/*\"\n \t()=@-:>") + ["//", "/*", "gate ", "qubit", "bit", "measure", "OPENQASM 3;", "if", "else"]
    for _ in range(600):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 80)))
        _valid(lint_qasm.lint_text(s))
    for _ in range(200):
        raw = bytes(rng.randrange(256) for _ in range(rng.randint(0, 200)))
        _valid(lint_qasm.lint_text(raw.decode("utf-8", "replace")))
        _valid(lint_qasm.lint_text(raw.decode("utf-8", "surrogateescape")))
    for weird in (None, 5, b"\xff\x00", [], "\x00", "{" * 20_000, "/*" * 10_000, '"' * 10_001):
        _valid(lint_qasm.lint_text(weird))  # type: ignore[arg-type]


def test_qasm_lint_is_fast_and_capped_on_large_input() -> None:
    body = GOOD + ("h q[7];\nfoo q[0]\n" * 70_000)
    big = body[:1_000_000]
    t = time.perf_counter()
    ds = lint_qasm.lint_text(big)
    assert time.perf_counter() - t < 10
    assert len(ds) <= lint_qasm.MAX_DIAGNOSTICS + 1
    _valid(ds)
    t = time.perf_counter()
    ds = lint_qasm.lint_text("h q[0];\n" * 400_000)  # 3.2 MB
    assert time.perf_counter() - t < 10
    assert any(d["severity"] == "info" and "longer than" in d["message"] for d in ds)


# ---------------------------------------------------------------- end to end


def test_installs_and_runs_every_command_in_its_own_process(tmp_path: Path, signing: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # Windows ignores HOME
    store = Store(tmp_path / "exts")
    sup = Supervisor(store)
    pkg = package.read(package.build(EXT, private_key_pem=signing))
    assert pkg.manifest.permissions == []
    store.install(pkg, granted=[], activation=Activation(check=lambda i, f, m: sup.activate_check(i, f, m)))
    try:
        ext = "qaulium.editor-tools"
        fn = {c["id"]: c["run"]["function"] for c in pkg.manifest.contributes["commands"]}
        # every formatter and linter names a command that exists
        for kind in ("formatters", "linters"):
            for item in pkg.manifest.contributes[kind]:
                assert item["command"] in fn

        def call(cmd: str, text: str, language: str) -> dict:
            return sup.call(ext, fn[f"{ext}.{cmd}"], {"text": text, "language": language})["value"]

        assert call("format-python", "x = 1   \r\n", "python") == {"text": "x = 1\n"}
        assert call("format-qasm", "OPENQASM 3.0;qubit q;h q;", "qasm") == {"text": "OPENQASM 3.0;\nqubit q;\nh q;\n"}
        assert call("format-markdown", "# T\ntext  \n", "markdown") == {"text": "# T\n\ntext\n"}
        d = call("lint-python", "import os\ndef f(:\n", "python")["diagnostics"]
        assert d and d[0]["severity"] == "error" and d[0]["line"] == 2
        d = call("lint-qasm", "OPENQASM 3.0;\nqubit[1] q;\nh q[3];\n", "qasm")["diagnostics"]
        assert [(x["line"], x["column"], x["severity"]) for x in d] == [(3, 3, "error")]
        assert call("lint-qasm", "\x00{{", "qasm")["diagnostics"]
    finally:
        sup.stop_all()
