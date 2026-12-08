"""qaulium.cpp-tools navigation: the declaration indexer and the commands built on it (definition, references,
symbols, headers, completion, hover), on a fixture project full of tricky comments, strings, macros, templates
and namespaces; plus fuzzing and a performance check."""

from __future__ import annotations

import os
import random
import sys
import textwrap
import time
from pathlib import Path

import pytest
from conftest import EXTENSIONS, needs_gcc

EXT = EXTENSIONS / "qaulium-cpp-tools"
ID = "qaulium.cpp-tools"
sys.path.insert(0, str(EXT / "python"))

from cpp_tools import decls, index, nav, scanner  # noqa: E402
from cpp_tools.config import Settings  # noqa: E402

VEC_H = textwrap.dedent('''\
    #ifndef VEC_H
    #define VEC_H
    #define VEC_MAX(a, b) ((a) > (b) ? (a) : (b))   // macro with parameters
    #define LONG_MACRO(x) \\
        do { (void)(x); } while (0)

    /* class Fake { int in_block_comment(); }; */
    // int in_line_comment(int);
    namespace geo {
    namespace detail {
    /// Squares a number.
    /// Used by Vec.
    inline int square(int v) { return v * v; }
    }  // namespace detail

    /**
     * A growable vector.
     */
    template <typename T, int N = (4 > 2 ? 4 : 2)>
    class Vec : public Base<T> {
    public:
        Vec() : size_(0), data_{} {}
        ~Vec();
        T& operator[](int i) { return data_[i]; }
        bool operator==(const Vec& other) const;
        int size() const { return size_; }
        static int instances;
    private:
        int size_;
        T data_[N];
    };

    enum class Color : unsigned { Red, Green = 2, Blue };
    struct Point { double x, y; };
    typedef struct Node { int value; struct Node *next; } Node_t;
    using Id = unsigned long;
    }  // namespace geo
    int helper(int a, int b);
    const char *banner = "int fake_in_string(void); /* not a comment */";
    #endif
    ''')

VEC_CPP = textwrap.dedent('''\
    #include "vec.h"
    #include <stdio.h>
    namespace geo {
    template <typename T, int N> Vec<T, N>::~Vec() {}
    template <typename T, int N> bool Vec<T, N>::operator==(const Vec& other) const { return size_ == other.size_; }
    int Vec<int>::instances = 0;
    }
    int helper(int a, int b) {
        auto lam = [](int q) { return q + 1; };
        const char *s = "helper(1, 2) in a string";
        // helper(3, 4) in a comment
        return a + b + geo::detail::square(lam(1)) + VEC_MAX(a, b);
    }
    int main(void) {
        geo::Vec<int> v;
        int helper_count = 0;           /* helperx must not match helper */
        return helper(v.size(), helper_count) + (int)v[0] + (int)sizeof(Node_t);
    }
    ''')

PROJECT = {
    "include/vec.h": VEC_H,
    "src/vec.cpp": VEC_CPP,
    "src/with space/ünï.hpp": "#pragma once\nstruct Weird { int w; };\n",
    "src/raw.cpp": 'const char *r = R"x( int fake_raw(); )x";\nint real_after_raw(void) { return 1; }\n',
    "build/skipped.h": "int skipped_dir_symbol(void);\n",
}


@pytest.fixture(scope="module")
def proj(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("proj dir (1)")
    for rel, text in PROJECT.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def host(make_host):
    h = make_host("cppnav")
    h.install("qaulium-cpp-tools")
    return h


def call(host, name: str, payload=None):
    return host.call(ID, f"cpp_tools.main:{name}", payload)


def pos_of(text: str, needle: str, nth: int = 0, offset: int = 0) -> tuple[int, int]:
    i = -1
    for _ in range(nth + 1):
        i = text.index(needle, i + 1)
    line = text.count("\n", 0, i) + 1
    return line, i - (text.rfind("\n", 0, i) + 1) + 1 + offset


# ---------------------------------------------------------------- the declaration reader


def syms(text: str) -> dict[tuple[str, str], dict]:
    return {(s["kind"], s["qname"]): s for s in decls.index_text(text)["symbols"]}


def test_symbol_kinds_on_the_fixture_header() -> None:
    s = syms(VEC_H)
    for key in [("macro", "VEC_MAX"), ("macro", "LONG_MACRO"), ("namespace", "geo"), ("namespace", "geo::detail"), ("function", "geo::detail::square"), ("class", "geo::Vec"),
                ("method", "geo::Vec::Vec"), ("method", "geo::Vec::~Vec"), ("method", "geo::Vec::operator[]"), ("method", "geo::Vec::operator=="), ("method", "geo::Vec::size"),
                ("member", "geo::Vec::instances"), ("member", "geo::Vec::size_"), ("member", "geo::Vec::data_"), ("enum", "geo::Color"), ("enumerator", "geo::Color::Green"),
                ("struct", "geo::Point"), ("member", "geo::Point::x"), ("member", "geo::Point::y"), ("struct", "geo::Node"), ("typedef", "geo::Node_t"), ("typedef", "geo::Id"),
                ("function", "helper"), ("variable", "banner")]:
        assert key in s, key
    assert s[("function", "helper")]["decl"] is True and s[("function", "geo::detail::square")]["decl"] is False
    assert s[("macro", "VEC_MAX")]["params"] == "(a, b)" and s[("macro", "VEC_MAX")]["line"] == 3
    assert s[("class", "geo::Vec")]["endLine"] > s[("class", "geo::Vec")]["line"]


def test_nothing_inside_comments_or_strings_is_indexed() -> None:
    names = {x["name"] for x in decls.index_text(VEC_H + VEC_CPP)["symbols"]}
    assert not names & {"Fake", "in_block_comment", "in_line_comment", "fake_in_string", "q"}
    r = decls.index_text(PROJECT["src/raw.cpp"])
    assert {x["name"] for x in r["symbols"]} == {"r", "real_after_raw"}


def test_out_of_class_definitions_and_initialisers() -> None:
    s = syms(VEC_CPP)
    assert ("method", "geo::Vec::~Vec") in s and ("method", "geo::Vec::operator==") in s
    assert ("function", "helper") in s and ("function", "main") in s
    assert ("variable", "helper_count") not in s  # locals are inside a function body
    assert {i["name"] for i in decls.index_text(VEC_CPP)["includes"]} == {"vec.h", "stdio.h"}


def test_constructor_init_list_braces_do_not_end_the_body_early() -> None:
    src = "struct A {\n  A() : x{1}, y(2), z{} { int inner = 3; }\n  int x, y, z;\n  int after() { return 1; }\n};\nint tail(void) { return 0; }\n"
    s = syms(src)
    assert ("method", "A::A") in s and ("method", "A::after") in s and ("function", "tail") in s
    assert ("variable", "inner") not in s and ("member", "A::inner") not in s


def test_extern_c_and_function_pointers_and_templates() -> None:
    src = 'extern "C" {\nvoid c_api(int);\nint (*cb)(int);\n}\ntypedef int (*handler_t)(int);\ntemplate <class T> T maxof(T a, T b) { return a > b ? a : b; }\ntemplate <> struct Traits<int> { static const int v = 1; };\n'
    s = syms(src)
    assert ("function", "c_api") in s and ("variable", "cb") in s and ("typedef", "handler_t") in s
    assert ("function", "maxof") in s and ("struct", "Traits") in s


def test_unbalanced_and_truncated_sources_never_raise() -> None:
    for src in ["}}}}", "{{{{", "class X {", "int f(", "#define", "#if\n#else\nint a() {\n#endif\n}", 'R"x(', "'", '"', "/*", "template<", "namespace {", "enum {", "struct S : B", "operator"]:
        r = decls.index_text(src)
        assert "error" not in r, src


def test_scanner_positions_are_one_based_and_exact() -> None:
    sc = scanner.scan("int a;\n  /* c */ int bb;\n")
    ids = [(t.text, t.line, t.col) for t in sc.tokens if t.kind == "id"]
    assert ids == [("int", 1, 1), ("a", 1, 5), ("int", 2, 11), ("bb", 2, 15)]
    assert [c.kind for c in sc.comments] == ["bc"]


# ---------------------------------------------------------------- fuzz and performance


def test_fuzz_random_text_and_bytes_never_raise() -> None:
    rng = random.Random(1234)
    alphabet = list("{}()[]<>;:,.#\"'\\/*=&-+!~ \t\n") + ["int ", "class ", "struct ", "template", "namespace ", "operator", "enum ", "typedef ", "#define ", "#include ", "R\"(", ")\"", "//", "/*", "*/", "::", "->", "x", "foo", "\u00e9", "\x00"]
    for _ in range(400):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 120)))
        r = decls.index_text(text)
        assert "error" not in r, repr(text)
        list(scanner.code_identifiers(scanner.scan(text)))
    for _ in range(100):
        raw = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 400)))
        text = raw.decode("utf-8", "replace")
        assert "error" not in decls.index_text(text)


def test_mutated_real_sources_never_raise() -> None:
    rng = random.Random(99)
    base = VEC_H + VEC_CPP
    for _ in range(150):
        cut = rng.randrange(len(base))
        text = base[:cut] + base[rng.randrange(len(base)):][: rng.randrange(80)]
        assert "error" not in decls.index_text(text)


def test_index_2000_files_is_fast_and_incremental(tmp_path: Path) -> None:
    for i in range(2000):
        d = tmp_path / f"mod{i % 40}"
        d.mkdir(exist_ok=True)
        (d / f"file{i}.cpp").write_text(
            f"#include \"file{i}.h\"\nnamespace m{i % 40} {{\nstruct Type{i} {{ int field{i}; int method{i}() const {{ return field{i}; }} }};\nint func{i}(int a) {{\n    // comment func{i}\n    return a + {i};\n}}\n}}\n#define MACRO{i} {i}\n",
            encoding="utf-8",
        )
    idx = index.Index(str(tmp_path), str(tmp_path / "cache"))
    t = time.perf_counter()
    st = idx.refresh()
    first = time.perf_counter() - t
    assert st["files"] == 2000 and st["reindexed"] == 2000 and st["errorCount"] == 0
    assert st["symbols"] >= 2000 * 5
    assert first < 40, f"indexing 2000 files took {first:.1f}s"
    t = time.perf_counter()
    st = idx.refresh()
    assert st["reindexed"] == 0 and time.perf_counter() - t < 5
    # a new Index object (a restarted service) loads the saved cache and re-indexes nothing
    st = index.Index(str(tmp_path), str(tmp_path / "cache")).refresh()
    assert st["reindexed"] == 0 and st["files"] == 2000
    # touching one file re-indexes exactly that one
    p = tmp_path / "mod3" / "file3.cpp"
    time.sleep(0.02)
    p.write_text(p.read_text(encoding="utf-8") + "int added_symbol(void);\n", encoding="utf-8")
    os.utime(p, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
    st = idx.refresh()
    assert st["reindexed"] == 1 and any(s["name"] == "added_symbol" for _, s in idx.all_symbols())
    t = time.perf_counter()
    r = nav.find_symbols(idx, "func1999")
    assert r["symbols"][0]["name"] == "func1999" and time.perf_counter() - t < 2
    t = time.perf_counter()
    refs = nav.references(idx, None, None, "func1999")
    assert [r["relPath"] for r in refs["references"]] == ["mod39/file1999.cpp"] * 2 or len(refs["references"]) == 1
    assert time.perf_counter() - t < 30


# ---------------------------------------------------------------- the commands, end to end through the Supervisor


def test_index_command_skips_build_dirs_and_reports(host, proj) -> None:
    st = call(host, "index_workspace", {"workspace": str(proj)})
    assert st["files"] == 4 and st["errorCount"] == 0 and st["symbols"] > 30
    names = {s["name"] for s in call(host, "symbols", {"workspace": str(proj), "query": ""})["symbols"]}
    assert "skipped_dir_symbol" not in names and "Weird" in names


def test_definition_prefers_definition_and_qualifier(host, proj) -> None:
    cpp = (proj / "src" / "vec.cpp").read_text(encoding="utf-8")
    line, col = pos_of(cpp, "helper(v.size()")
    r = call(host, "definition", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": line, "column": col + 1})
    assert r["found"] and r["locations"][0]["isDeclaration"] is False and r["locations"][0]["relPath"] == "src/vec.cpp"
    assert {loc["isDeclaration"] for loc in r["locations"]} == {True, False}  # the prototype in vec.h is offered too
    line, col = pos_of(cpp, "square(lam")
    r = call(host, "definition", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": line, "column": col})
    assert r["locations"][0]["qname"] == "geo::detail::square" and r["locations"][0]["relPath"] == "include/vec.h"
    line, col = pos_of(cpp, "VEC_MAX(a, b);")
    r = call(host, "definition", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": line, "column": col})
    assert r["locations"][0]["kind"] == "macro" and r["locations"][0]["line"] == 3


def test_definition_on_comment_string_and_unknown(host, proj) -> None:
    cpp = (proj / "src" / "vec.cpp").read_text(encoding="utf-8")
    line, col = pos_of(cpp, "helper(3, 4)")
    r = call(host, "definition", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": line, "column": col + 2})
    assert r["found"] is False and "not on an identifier" in r["reason"]
    line, col = pos_of(cpp, "helper(1, 2)")
    assert call(host, "definition", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": line, "column": col + 2})["found"] is False
    r = call(host, "definition", {"workspace": str(proj), "text": "int q = unknown_thing;\n", "line": 1, "column": 10})
    assert r["found"] is False and "no declaration" in r["reason"]


def test_definition_uses_unsaved_text(host, proj) -> None:
    text = "int brand_new_function(void) { return 1; }\nint z = brand_new_function();\n"
    r = call(host, "definition", {"workspace": str(proj), "path": str(proj / "src" / "new.cpp"), "text": text, "line": 2, "column": 10})
    assert r["found"] and r["locations"][0]["line"] == 1 and r["locations"][0]["relPath"] == "src/new.cpp"


def test_find_references_is_token_aware(host, proj) -> None:
    r = call(host, "references", {"workspace": str(proj), "symbol": "helper"})
    where = sorted((x["relPath"], x["line"]) for x in r["references"])
    assert where == [("include/vec.h", 38), ("src/vec.cpp", 8), ("src/vec.cpp", 17)]  # not the string, comment or 'helper_count'
    assert sum(x["isDeclaration"] for x in r["references"]) == 2
    assert all(x["endColumn"] - x["column"] == len("helper") for x in r["references"])
    assert r["semantic"] is False and "name-based" in r["note"]
    cnt = call(host, "references", {"workspace": str(proj), "symbol": "helper_count"})["references"]
    assert len(cnt) == 2
    by_cursor = call(host, "references", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": 8, "column": 6})
    assert len(by_cursor["references"]) == 3
    assert call(host, "references", {"workspace": str(proj), "symbol": "not an identifier"})["references"] == []
    assert call(host, "references", {"workspace": str(proj), "symbol": "fake_in_string"})["references"] == []
    assert call(host, "references", {"workspace": str(proj), "symbol": "fake_raw"})["references"] == []


def test_find_references_sees_macro_use_in_preprocessor_lines(host, proj) -> None:
    refs = call(host, "references", {"workspace": str(proj), "symbol": "VEC_H"})["references"]
    assert {x["line"] for x in refs} == {1, 2}


def test_find_symbols_ranking_and_filters(host, proj) -> None:
    r = call(host, "symbols", {"workspace": str(proj), "query": "vec"})
    assert r["symbols"][0]["name"] == "Vec" or r["symbols"][0]["name"].lower().startswith("vec")
    kinds = call(host, "symbols", {"workspace": str(proj), "query": "", "kinds": ["macro"]})["symbols"]
    assert {s["name"] for s in kinds} == {"VEC_H", "VEC_MAX", "LONG_MACRO"}
    assert call(host, "symbols", {"workspace": str(proj), "query": "color"})["symbols"][0]["kind"] == "enum"
    assert call(host, "symbols", {"workspace": str(proj), "query": "", "limit": 3})["truncated"] is True
    assert call(host, "symbols", {"workspace": str(proj), "query": "zzzzzz"})["symbols"] == []


def test_workspace_errors_are_structured(host) -> None:
    from qstudio_ext.service import ServiceError

    with pytest.raises(ServiceError) as e:
        call(host, "symbols", {"workspace": "Z:/no/such/folder", "query": "x"})
    assert "is not a folder" in str(e.value)


@needs_gcc
def test_header_resolution(host, proj, settings) -> None:
    cpp = str(proj / "src" / "vec.cpp")
    r = call(host, "header", {"workspace": str(proj), "path": cpp, "include": "vec.h"})
    assert r["found"] and r["how"] == "workspace" and r["path"].endswith(os.path.join("include", "vec.h")) and os.path.isfile(r["path"])
    r = call(host, "header", {"workspace": str(proj), "path": cpp, "include": "stdio.h", "angle": True})
    assert r["found"] and r["how"] == "system" and os.path.isfile(r["path"])
    r = call(host, "header", {"workspace": str(proj), "path": cpp, "include": "with space/ünï.hpp"})
    assert r["found"] and os.path.isfile(r["path"])
    r = call(host, "header", {"workspace": str(proj), "path": cpp, "include": "nonexistent_header.h"})
    assert r["found"] is False and "includePaths" in r["fix"] and r["tried"]
    r = call(host, "header", {"workspace": str(proj), "path": cpp, "line": 1})
    assert r["found"] and r["path"].endswith("vec.h")
    r = call(host, "header", {"workspace": str(proj), "path": cpp, "line": 8})
    assert r["found"] is False and "not an #include" in r["reason"]
    settings("qaulium.cpp-tools", {"includePaths": "include"})
    assert call(host, "header", {"workspace": str(proj), "path": cpp, "include": "vec.h", "angle": True})["how"] == "include-path"
    # relative to the including file wins for quotes
    (proj / "src" / "vec.h").write_text("// shadow\n", encoding="utf-8")
    try:
        assert call(host, "header", {"workspace": str(proj), "path": cpp, "include": "vec.h"})["how"] == "relative"
    finally:
        (proj / "src" / "vec.h").unlink()


def test_definition_on_include_line_goes_to_the_header(host, proj) -> None:
    r = call(host, "definition", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": 1, "column": 12})
    assert r["kind"] == "header" and r["found"] and r["path"].endswith("vec.h")


def test_hover_has_declaration_and_comment(host, proj) -> None:
    cpp = (proj / "src" / "vec.cpp").read_text(encoding="utf-8")
    line, col = pos_of(cpp, "square(lam")
    r = call(host, "hover", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": line, "column": col})
    assert r["found"] and r["declaration"] == "inline int square(int v)" and r["documentation"] == "Squares a number.\nUsed by Vec."
    line, col = pos_of(cpp, "geo::Vec<int> v", offset=6)
    r = call(host, "hover", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": line, "column": col})
    assert r["found"] and r["kind"] == "class" and "A growable vector." in r["documentation"] and "class Vec" in r["declaration"]
    line, col = pos_of(cpp, "VEC_MAX(a, b);")
    r = call(host, "hover", {"workspace": str(proj), "path": str(proj / "src" / "vec.cpp"), "line": line, "column": col})
    assert r["kind"] == "macro" and r["declaration"].startswith("#define VEC_MAX")
    assert call(host, "hover", {"workspace": str(proj), "text": "int a;\n", "line": 1, "column": 1})["found"] is False


def test_completion_is_lexical_and_says_so(host, proj) -> None:
    text = "int main(void) {\n  geo::Vec<int> v;\n  v.\n  geo::\n  hel\n  ret\n}\n"
    base = {"workspace": str(proj), "text": text}
    r = call(host, "complete", {**base, "line": 3, "column": 5})
    labels = {i["label"] for i in r["items"]}
    assert r["scope"] == "member" and {"size", "instances"} <= labels and "helper" not in labels
    assert r["semantic"] is False and "not know types" in r["note"] and r["confidence"] == "medium"
    r = call(host, "complete", {**base, "line": 4, "column": 8})
    assert r["scope"] == "qualified" and {"Vec", "Color", "Point"} <= {i["label"] for i in r["items"]}
    r = call(host, "complete", {**base, "line": 5, "column": 6})
    got = {i["label"]: i["source"] for i in r["items"]}
    assert got["helper"] == "index"
    r = call(host, "complete", {**base, "line": 6, "column": 6})
    assert {"return": "keyword"}.items() <= {i["label"]: i["source"] for i in r["items"]}.items()
    r = call(host, "complete", {"workspace": str(proj), "text": "int main(void) {\n  unknown.\n}\n", "line": 2, "column": 11})
    assert r["confidence"] == "low"
    r = call(host, "complete", {"text": "whi", "line": 1, "column": 4})
    assert "warning" in r and "while" in {i["label"] for i in r["items"]}


def test_scope_helpers_directly(proj) -> None:
    idx = index.Index(str(proj))
    idx.refresh()
    assert nav.comment_above("// a\n// b\nint x;\n", 3) == "a\nb"
    assert nav.comment_above("/* one\n * two */\nint x;\n", 3) == "one\ntwo"
    assert nav.comment_above("// a\n\nint x;\n", 3) == ""
    assert nav.resolve_include("vec.h", False, None, idx, Settings())["found"] is True
