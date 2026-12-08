"""The first-party qaulium.themes pack: every theme passes the real validator and is readable (WCAG contrast)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from extkit import make_key

from qstudio_ext import package, trust
from qstudio_ext.manifest import THEME_TOKENS, parse

ROOT = Path(__file__).resolve().parents[2] / "extensions" / "qaulium-themes"
RAW = json.loads((ROOT / "extension.json").read_text())
THEMES = RAW["contributes"]["themes"]
CODE = ("codeKeyword", "codeString", "codeNumber", "codeFn", "codeType", "codeComment", "codeIdent", "codePunct")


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


def test_manifest_accepted_cleanly() -> None:
    files = {p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*") if p.is_file()}
    m = parse(RAW, files=files)
    assert m.rejected == [] and m.warnings == []
    assert len(THEMES) >= 6


def test_ids_unique_and_coverage() -> None:
    ids = [t["id"] for t in THEMES]
    assert len(set(ids)) == len(ids)
    kinds = [t["uiTheme"] for t in THEMES]
    assert kinds.count("light") >= 2 and kinds.count("dark") >= 2
    assert sum("high-contrast" in i for i in ids) == 2


@pytest.mark.parametrize("theme", THEMES, ids=[t["id"] for t in THEMES])
def test_theme_is_complete_and_readable(theme: dict) -> None:
    c = theme["colors"]
    assert set(c) == set(THEME_TOKENS)
    bg = c["background"]
    assert contrast(c["foreground"], bg) >= 4.5
    assert contrast(c["foreground"], c["panel"]) >= 4.5
    assert contrast(c["mutedForeground"], c["panel"]) >= 4.5
    assert contrast(c["mutedForeground"], bg) >= 4.5
    assert contrast(c["accent"], bg) >= 3
    assert contrast(c["accentForeground"], c["accent"]) >= 4.5
    for t in ("danger", "statusOk", "statusWarn", "statusError", "faintForeground"):
        assert contrast(c[t], bg) >= 3, t
    for t in CODE:
        assert contrast(c[t], bg) >= 4.5, t
    assert (_lum(bg) < 0.18) == (theme["uiTheme"] == "dark")


def test_package_builds_and_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    pem, key = make_key(tmp_path)
    trust.use_keys([key])
    try:
        pkg = package.read(package.build(ROOT, private_key_pem=pem))
        assert pkg.manifest.id == "qaulium.themes"
        assert len(pkg.manifest.contributes["themes"]) == len(THEMES)
    finally:
        trust.use_keys(None)
