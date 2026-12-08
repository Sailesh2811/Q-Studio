"""Editor contributions: themes, snippets, formatters, linters (manifest checks)."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_ext import manifest

PY = {"path": "python"}
FILES = {"python/acme_svc/main.py"}


def base(**over: Any) -> dict:
    m: dict[str, Any] = {"apiVersion": 1, "id": "acme.tools", "version": "1.0.0", "engines": {"qaulium-studio": "^0.9.0-beta.1"}, "displayName": "Acme", "publisher": "Acme"}
    m.update(over)
    return m


def svc(id_: str = "acme.tools.fmt") -> dict:
    return {"id": id_, "title": "Svc", "run": {"kind": "service", "function": "acme_svc.main:fmt"}}


def parse(**contributes: Any) -> manifest.Manifest:
    return manifest.parse(base(python=PY, contributes=contributes), files=FILES)


def theme(**over: Any) -> dict:
    t = {"id": "acme.tools.dark", "title": "Dark", "uiTheme": "dark", "colors": {"background": "#000", "foreground": "#ffffff"}}
    t.update(over)
    return t


def snippet(**over: Any) -> dict:
    s = {"id": "acme.tools.loop", "language": "python", "prefix": "forr", "body": "for ${1:i} in range(${2:n}):\n\t${}", "description": "loop", "title": "For"}
    s.update(over)
    return s


def fmt_item(**over: Any) -> dict:
    f = {"id": "acme.tools.f", "title": "F", "language": "python", "command": "acme.tools.fmt"}
    f.update(over)
    return f


def reasons(m: manifest.Manifest) -> str:
    return " | ".join(r["reason"] for r in m.rejected)


def test_kinds_are_used() -> None:
    for k in ("themes", "snippets", "formatters", "linters"):
        assert manifest.KINDS[k] == "used"


def test_valid_items_load() -> None:
    m = parse(
        commands=[svc("acme.tools.fmt"), svc("acme.tools.lint")],
        themes=[theme(), theme(id="acme.tools.light", uiTheme="light", colors={"background": "#FFF", "foreground": "#111111", "accent": "#abc"})],
        snippets=[snippet(), {"id": "acme.tools.q", "language": "qasm", "prefix": "h", "body": "h q[${1:0}];"}],
        formatters=[fmt_item(title="Fmt")],
        linters=[fmt_item(id="acme.tools.l", title="Lint", language="qasm", command="acme.tools.lint")],
    )
    assert m.rejected == []
    assert [t["id"] for t in m.contributes["themes"]] == ["acme.tools.dark", "acme.tools.light"]
    assert m.contributes["snippets"][0]["prefix"] == "forr" and "description" not in m.contributes["snippets"][1]
    assert m.contributes["formatters"][0] == {"id": "acme.tools.f", "title": "Fmt", "language": "python", "command": "acme.tools.fmt"}
    assert m.contributes["linters"][0]["command"] == "acme.tools.lint"
    assert m.summary()["contributes"]["themes"] == ["acme.tools.dark", "acme.tools.light"]


@pytest.mark.parametrize("bad", ["url(http://x)", "red", "#12345", "#ggg", "rgb(0,0,0)", "#000000;x", "#fff\n", "#ffffff\n", 5, None])
def test_bad_colours_are_refused(bad: Any) -> None:
    m = parse(themes=[theme(colors={"background": "#000", "foreground": bad})])
    assert "themes" not in m.contributes and "must be #rgb or #rrggbb" in reasons(m)


def test_theme_other_rejections() -> None:
    cases = [
        (theme(colors={"background": "#000", "foreground": "#fff", "wallpaper": "#fff"}), "unknown colour token"),
        (theme(colors={"foreground": "#fff"}), "must include background"),
        (theme(colors={"background": "#000"}), "must include foreground"),
        (theme(colors={}), "needs 'colors'"),
        (theme(uiTheme="blue"), "uiTheme"),
        (theme(id="other.dark"), "must start with the extension id"),
        (theme(title="x" * 61), "'title'"),
    ]
    for item, why in cases:
        m = parse(themes=[item])
        assert "themes" not in m.contributes and why in reasons(m), why


def test_too_many_colours(monkeypatch: pytest.MonkeyPatch) -> None:
    full = {t: "#123456" for t in manifest.THEME_TOKENS}
    assert len(full) == 24 and parse(themes=[theme(colors=full)]).rejected == []
    monkeypatch.setattr(manifest, "THEME_TOKENS", manifest.THEME_TOKENS[:-1])
    m = parse(themes=[theme(colors=full)])
    assert "at most 23 colours" in reasons(m)


def test_snippet_rejections() -> None:
    cases = [
        (snippet(language="rust"), "snippet language"),
        (snippet(prefix="a b"), "without whitespace"),
        (snippet(prefix="a\tb"), "without whitespace"),
        (snippet(prefix=""), "without whitespace"),
        (snippet(prefix="p" * 41), "without whitespace"),
        (snippet(body="x" * 4001), "'body'"),
        (snippet(body=""), "'body'"),
        (snippet(description="d" * 201), "'description'"),
        (snippet(title="t" * 61), "'title'"),
        (snippet(id="other.loop"), "must start with the extension id"),
    ]
    for item, why in cases:
        m = parse(snippets=[item])
        assert "snippets" not in m.contributes and why in reasons(m), why
    assert parse(snippets=[snippet(body="x" * 4000, prefix="p" * 40)]).rejected == []


def test_formatter_and_linter_command_checks() -> None:
    ok = fmt_item(id="acme.tools.ok")
    missing = fmt_item(id="acme.tools.missing", command="acme.tools.nope")
    view = {"id": "acme.tools.open", "title": "Open", "run": {"kind": "openView", "view": "acme.tools.v"}}
    notsvc = fmt_item(id="acme.tools.notsvc", command="acme.tools.open")
    foreign = fmt_item(id="other.x")
    for kind in ("formatters", "linters"):
        m = parse(commands=[svc(), view], **{kind: [ok, missing, notsvc, foreign]})
        assert [c["id"] for c in m.contributes[kind]] == ["acme.tools.ok"]
        r = reasons(m)
        assert "is not a command this extension declares" in r and "must be a service command" in r and "must start with the extension id" in r


def test_command_refused_so_formatter_refused() -> None:
    # No python package: the service command is refused, so the formatter naming it is too.
    m = manifest.parse(base(contributes={"commands": [svc()], "formatters": [fmt_item()]}))
    assert "commands" not in m.contributes and "formatters" not in m.contributes
    assert "needs the extension's python package" in reasons(m) and "is not a command this extension declares" in reasons(m)


def test_formatter_language_and_title() -> None:
    m = parse(commands=[svc()], formatters=[fmt_item(language="Py thon"), fmt_item(title="")])
    assert "formatters" not in m.contributes and "'language'" in reasons(m) and "'title'" in reasons(m)


def test_duplicates_are_refused() -> None:
    f = fmt_item()
    m = parse(commands=[svc()], themes=[theme(), theme()], snippets=[snippet(), snippet()], formatters=[f, f], linters=[f, f])
    for k in ("themes", "snippets", "formatters", "linters"):
        assert len(m.contributes[k]) == 1
    assert [r["reason"] for r in m.rejected] == ["declared twice in this manifest"] * 4


def test_one_bad_item_does_not_stop_the_rest() -> None:
    m = parse(themes=[theme(uiTheme="x"), theme(id="acme.tools.ok")])
    assert [t["id"] for t in m.contributes["themes"]] == ["acme.tools.ok"] and len(m.rejected) == 1


def test_schema_contributes_is_free_form() -> None:
    assert manifest.schema()["properties"]["contributes"] == {"type": "object"}
