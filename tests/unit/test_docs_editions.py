"""The docs site never publishes internal material, and the hosted edition leaves out self-host pages.

Found 2026-11-11: studio.qauliumai.com/docs published every page under docs/, including THREAT_MODEL.md, the leaked-key
incident report, GO_NO_GO, the risk register, internal hostnames and every plan. docs/.vitepress/config.mts excludes
them from every edition (srcExclude) and, with DOCS_EDITION=hosted, also the self-host pages; links to an unpublished
page are unlinked at build time. The docs CI job builds both editions and fails on any dead link."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIG = (ROOT / "docs" / ".vitepress" / "config.mts").read_text(encoding="utf-8")


def internal() -> list[str]:
    m = re.search(r"srcExclude:\s*\[([^\]]*)\]", CONFIG)
    assert m, "srcExclude is a literal list (scripts/check_banned_names.py reads it)"
    return re.findall(r'"([^"]+)"', m.group(1))


def hosted_only() -> list[str]:
    m = re.search(r"const HOSTED_ONLY_EXCLUDE = \[([^\]]*)\]", CONFIG)
    assert m
    return re.findall(r'"([^"]+)"', m.group(1))


def excluded(page: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(page, p.replace("**", "*")) and ("/" not in page or "/" in p or "**" in p) for p in patterns)


@pytest.mark.parametrize(
    "page",
    [
        "THREAT_MODEL.md",
        "release/INCIDENT_EXPOSED_KEY.md",
        "release/GO_NO_GO.md",
        "release/RISK_REGISTER.md",
        "release/CLOUD_CONFIG_CHECKLIST.md",
        "release/SECURITY_SIGNOFF_PACKAGE.md",
        "operations/runbooks/disaster-recovery.md",
        "CUSTOMERS.md",
        "PLAN_1_9.md",
        "M2_PLAN.md",
        "AUDIT.md",
        "TRUTH_AUDIT.md",
        "middleware/PLAN.md",
        "multiphysics/PLAN.md",
        "architecture/ADMIN_CONTRACT.md",
    ],
)
def test_internal_material_is_never_published(page: str) -> None:
    assert (ROOT / "docs" / page).exists(), f"{page} moved: update this test"
    assert excluded(page, internal()), f"{page} would be published"


@pytest.mark.parametrize("page", ["guide/local-install.md", "guide/self-host.md", "reference/configuration.md", "architecture/overview.md"])
def test_the_hosted_edition_leaves_out_self_host_pages(page: str) -> None:
    assert excluded(page, hosted_only()) and not excluded(page, internal())


def test_the_vercel_build_uses_the_hosted_edition() -> None:
    script = (ROOT / "frontend" / "scripts" / "build-docs.mjs").read_text(encoding="utf-8")
    assert 'DOCS_EDITION: "hosted"' in script


def test_user_pages_do_not_tell_people_to_install_anything() -> None:
    for page in ("index.md", "guide/getting-started.md", "guide/sign-in.md", "guide/status.md", "guide/faq.md", "project/troubleshooting.md", "guide/api-usage.md"):
        text = (ROOT / "docs" / page).read_text(encoding="utf-8")
        for bad in ("localhost", "uv run", "npm run dev", "laptop install", "the owner", "QSTUDIO_AUTH"):
            assert bad not in text, f"{page}: {bad!r}"
