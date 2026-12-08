#!/usr/bin/env python3
"""Check the "not covered" register and the cloud checklist against the repository (PLAN_1_12 §11).

    uv run python scripts/check_register.py          # CI: backend job; exit 1 with every problem listed

What it checks in ``docs/release/NOT_COVERED_REGISTER.md`` and ``docs/release/CLOUD_CONFIG_CHECKLIST.md``:

* **Files exist.** Every repository path the two documents cite (in `inline code` or in a code block) exists.
  ``path:12`` or ``path:12-30`` also needs the file to have that many lines; ``tests/…py::test_name`` needs
  ``def test_name`` in that file. A path a document expects to be missing (``docs/SECURITY_SIGNOFF.md``, which
  only a person creates) is declared in the document with ``<!-- check_register: absent-ok <path> -->``.
* **Register rows.** Every row's status is one of the six statuses; every ``Done`` row cites a file or a test
  that exists; every ID appears in one row only; the "Count by status" table matches the rows.
* **Coverage.** Every Appendix A seed item of the Phase 1.12 prompt (``APPENDIX_A``) and every item the
  milestones flagged (``FLAGGED``) has a row.
* **Names.** Every ``QSTUDIO_*`` variable the documents name (test gates ``QSTUDIO_IT_*`` aside) is declared in
  ``backend/qstudio_api/qstudio_api/settings.py``, and every ``qstudio <command> [<subcommand>]`` they show exists
  in the CLI.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTER = "docs/release/NOT_COVERED_REGISTER.md"
CHECKLIST = "docs/release/CLOUD_CONFIG_CHECKLIST.md"

STATUSES = ("Done", "Partial", "Not built", "Flagged off", "Needs decision", "Needs legal review")

# The seed list (Appendix A of the Phase 1.12 prompt), one ID per item. The register's rows carry these IDs.
APPENDIX_A: dict[str, str] = {
    "A01": "QPU twins (spec, characterized, live, designed)",
    "A02": "QPU Weather Report",
    "A03": "Machine Builder",
    "A04": "Quantum Package registry: public packages, forks, stars, issues, pull requests, GitHub sync, Quantum CI, README badge",
    "A05": "Package marketplace with per-call pricing; POST /instances pull API",
    "A06": "MCP server for agent access",
    "A07": "Classical solver nodes",
    "A08": "Multiphysics Engine",
    "A09": "Real-hardware error mitigation, calibration-based noise models, best-qubit selection",
    "A10": "Real QPU adapters verified on live hardware (IBM Runtime, Braket)",
    "A11": "AI: copilot, agent teams, micro-models, Model Garden, Research OS agents",
    "A12": "Third-party synthesis-platform adapter",
    "A13": "GPU workers (MENOS CUDA build)",
    "A14": "macOS and ARM support",
    "A15": "Kubernetes driver (stub)",
    "A16": "Team workspaces, organizations and roles",
    "A17": "SSO/SAML",
    "A18": "MFA",
    "A19": "Account deletion and data export",
    "A20": "Payments: provider, invoices, taxes, refunds",
    "A21": "Top-up flow for Batteries",
    "A22": "Real plan pricing and Batteries conversion rates",
    "A23": "Admin console",
    "A24": "Dataset marketplace moderation operations and takedown handling",
    "A25": "Legal review of seed dataset licences",
    "A26": "Mascot final design and name approvals",
    "A27": "Logo and product name consistency",
    "A28": "Domain, DNS, TLS, CDN",
    "A29": "CORS origins and cookie domains",
    "A30": "WAF and DDoS protection at the edge",
    "A31": "Production database, queue/cache and bucket on the cloud provider",
    "A32": "Connection pooling",
    "A33": "Backups and restore drills",
    "A34": "Bucket backups",
    "A35": "Data retention periods",
    "A36": "Secrets generation and rotation; secret storage",
    "A37": "Email provider (invites, alerts, password reset); SPF/DKIM/DMARC",
    "A38": "Error tracking",
    "A39": "Logging, metrics, tracing",
    "A40": "Uptime checks, alerting and on-call; status page",
    "A41": "Spend caps, hard usage limits, per-service resource limits, cost alerts",
    "A42": "CI/CD to staging and production, environment promotion",
    "A43": "Zero-downtime migrations",
    "A44": "Load, soak and failure-injection tests in the cloud",
    "A45": "Independent security review and penetration test",
    "A46": "Human sign-off that unlocks public URLs",
    "A47": "Product analytics and activation/retention metrics",
    "A48": "Terms of Service, Privacy Policy, cookie notice, AUP, DPA, support and SLA terms",
    "A49": "Data-protection compliance; data residency",
    "A50": "Third-party licence obligations (copyleft in shipped images)",
    "A51": "Trademark clearance for names and logo",
    "A52": "Export-control and sanctions review",
    "A53": "Abuse prevention and incident response plan",
    "A54": "Accessibility audit by a human",
    "A55": "Internationalisation",
    "A56": "Browser and device support matrix; mobile layout",
    "A57": "In-app onboarding, video or tutorial content, support channels",
}

# Items the Phase 1.12 milestones flagged for the register.
FLAGGED: dict[str, str] = {
    "F01": "Monitor light mode / laptop light mode",
    "F02": "Decision-6 runtime writer",
    "F03": "Real prices; free.log_gb and warm_worker_hour",
    "F04": "Railway or non-Docker drivers for Databases, Functions, Compute",
    "F05": "Storage on Railway",
    "F06": "Wake for Railway instances",
    "F07": "S3 features not built (KI-S3-1)",
    "F08": "Engine image rebuilds",
    "F09": "Rotation gaps",
    "F10": "Cookie-based auth",
    "F11": "Error-tracking SDK",
    "F12": "ClamAV in the cloud",
    "F13": "Kubernetes driver not release-ready (KI-K8S-1/2)",
    "F14": "Railway deploymentRollback fast path",
    "F15": "Little Fire frame budget (KI-PERF-1)",
    "F16": "Re-measure API throughput (KI-PERF-2)",
    "F17": "Product DB newer-than-code refusal (KI-DB-1)",
    "F18": "blender_jobs table (KI-DB-2)",
    "F19": "Committed Groq key in backend/qroq.api",
    "F20": "The separate agent panel's unused dialog (deleted with the panel)",
    "F21": "Unused provider variables in .env.example",
    "F22": "Scan acceptances expiring 2026-11-23",
    "F23": "Product licence",
    "F24": "Name spelled several ways",
}

ID_CELL = re.compile(r"^[AFX]\d{2}(?:,\s*[AFX]\d{2})*$")
INLINE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.S | re.M)
ABSENT_OK = re.compile(r"<!--\s*check_register:\s*absent-ok\s+(\S+)\s*-->")
PATH_TOKEN = re.compile(r"^(?P<path>[A-Za-z0-9_.@/\-]+?)(?:::(?P<test>[A-Za-z_][A-Za-z0-9_]*))?(?::(?P<line>\d+)(?:-(?P<end>\d+))?)?$")
ROOT_FILES = re.compile(r"^(LICENSE|NOTICE|README\.md|CHANGELOG\.md|\.env\.example|docker-compose[\w.-]*\.yml|pyproject\.toml|uv\.lock)$")
VAR = re.compile(r"\bQSTUDIO_(?!IT_)[A-Z0-9_]*[A-Z0-9]\b(?![_*])")  # QSTUDIO_IT_* gate tests, not settings
CLI = re.compile(r"(?<![\w./-])qstudio ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?")


@dataclass
class Row:
    ids: list[str]
    status: str
    text: str
    line: int


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)

    def add(self, doc: str, line: int, message: str) -> None:
        self.problems.append(f"{doc}:{line}: {message}")


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def code_tokens(text: str) -> list[tuple[str, int, bool]]:
    """``(token, line, inline)`` for every inline code span and every whitespace-separated word of a code block."""
    out: list[tuple[str, int, bool]] = []
    fenced: list[tuple[int, int]] = []
    for m in FENCE.finditer(text):
        fenced.append((m.start(), m.end()))
        base = _line_of(text, m.start(1))
        for i, line in enumerate(m.group(1).splitlines()):
            for word in line.split():
                out.append((word.strip("\"'(),;"), base + i, False))
    for m in INLINE.finditer(text):
        if any(a <= m.start() < b for a, b in fenced):
            continue
        for word in m.group(1).split():
            out.append((word.strip("\"'(),;"), _line_of(text, m.start()), True))
    return out


def _root_entries(root: Path) -> set[str]:
    return {p.name for p in root.iterdir() if p.name not in (".git", "node_modules")}


def check_path(token: str, root: Path, entries: set[str], inline: bool) -> tuple[bool, str | None]:
    """``(is_a_repo_path, problem)``. Tokens that are not repository paths (URLs, routes, placeholders) are skipped."""
    if any(c in token for c in "<>$*…{}~") or token.startswith(("/", "http", "-")):
        return False, None
    m = PATH_TOKEN.match(token)
    if not m:
        return False, None
    path = m.group("path").rstrip("/")
    first = path.split("/", 1)[0]
    if "/" in path:
        if first not in entries:
            return False, None
    elif not (inline and ROOT_FILES.match(path)):
        return False, None
    target = root / path
    if not target.exists():
        return True, f"`{token}`: {path} does not exist"
    if m.group("line"):
        if not target.is_file():
            return True, f"`{token}`: {path} is not a file"
        n = len(target.read_text(errors="replace").splitlines())
        last = int(m.group("end") or m.group("line"))
        if last > n:
            return True, f"`{token}`: {path} has only {n} lines"
    if m.group("test"):
        if not target.is_file() or not re.search(rf"^\s*(?:async\s+)?def {re.escape(m.group('test'))}\(", target.read_text(errors="replace"), re.M):
            return True, f"`{token}`: no test {m.group('test')} in {path}"
    return True, None


def register_rows(text: str) -> list[Row]:
    rows: list[Row] = []
    for i, line in enumerate(text.splitlines(), 1):
        if not line.startswith("| "):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and ID_CELL.match(cells[0]):
            rows.append(Row([x.strip() for x in cells[0].split(",")], cells[2], line, i))
    return rows


def _count_table(text: str) -> dict[str, tuple[int, int]]:
    """``{status: (count, line)}`` from the table under "## Count by status"."""
    out: dict[str, tuple[int, int]] = {}
    start = text.find("## Count by status")
    if start < 0:
        return out
    base = _line_of(text, start)
    for i, line in enumerate(text[start:].splitlines()[1:], base + 1):
        if line.startswith("## "):
            break
        cells = [c.strip().strip("*") for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[1].isdigit():
            out[cells[0]] = (int(cells[1]), i)
    return out


def check_documents(
    docs: Mapping[str, str],
    root: Path,
    *,
    declared: set[str] | None = None,
    cli: Mapping[str, set[str]] | None = None,
    seeds: Iterable[str] = (*APPENDIX_A, *FLAGGED),
    register: str = REGISTER,
) -> Report:
    """Every check above on ``docs`` (name → text). ``declared``/``cli`` = None skips the name checks."""
    report = Report()
    entries = _root_entries(root)
    for name, text in docs.items():
        absent_ok = set(ABSENT_OK.findall(text))
        for token, line, inline in code_tokens(text):
            is_path, problem = check_path(token, root, entries, inline)
            if is_path and problem and token.split("::")[0].split(":")[0].rstrip("/") not in absent_ok:
                report.add(name, line, problem)
        if declared is not None:
            for m in VAR.finditer(text):
                if m.group(0) not in declared:
                    report.add(name, _line_of(text, m.start()), f"{m.group(0)} is not declared in settings.py")
        if cli is not None:
            for m in CLI.finditer(text):
                cmd, sub = m.group(1), m.group(2)
                if cmd not in cli:
                    report.add(name, _line_of(text, m.start()), f"`qstudio {cmd}` is not a CLI command")
                elif sub and cli[cmd] and sub not in cli[cmd]:
                    report.add(name, _line_of(text, m.start()), f"`qstudio {cmd} {sub}` is not a CLI command")

    register_text = docs.get(register)
    if register_text is None:
        report.add(register, 0, "missing")
        return report
    text = register_text
    rows = register_rows(text)
    entries_seen: dict[str, int] = {}
    for row in rows:
        if row.status not in STATUSES:
            report.add(register, row.line, f"{', '.join(row.ids)}: status {row.status!r} is not one of {', '.join(STATUSES)}")
        report.counts[row.status] += 1
        for rid in row.ids:
            if rid in entries_seen:
                report.add(register, row.line, f"{rid} has a row already (line {entries_seen[rid]})")
            entries_seen[rid] = row.line
        if row.status == "Done":
            cited = [t for t, _, inline in code_tokens(row.text) if inline and check_path(t, root, entries, True) == (True, None)]
            if not cited:
                report.add(register, row.line, f"{', '.join(row.ids)} is Done but cites no existing file or test")
    for rid in seeds:
        if rid not in entries_seen:
            title = APPENDIX_A.get(rid) or FLAGGED.get(rid) or ""
            report.add(register, 0, f"{rid} ({title}) has no row")
    table = _count_table(text)
    if table:
        for status in STATUSES:
            want, line = table.get(status, (0, 0))
            if want != report.counts[status]:
                report.add(register, line, f"count table says {want} {status}, the rows have {report.counts[status]}")
        total, line = table.get("Total", (0, 0))
        if total != len(rows):
            report.add(register, line, f"count table says {total} rows in total, there are {len(rows)}")
    return report


def declared_settings() -> set[str]:
    from qstudio_api.settings import SETTINGS

    return {s.name for s in SETTINGS}


def cli_commands() -> dict[str, set[str]]:
    import typer.main
    from qstudio_cli.main import app  # type: ignore[import-untyped]

    group = typer.main.get_command(app)
    commands: dict[str, object] = getattr(group, "commands", {})  # a group (Typer may bundle its own click)
    return {name: set(getattr(cmd, "commands", {})) for name, cmd in commands.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=ROOT, help="repository root (default: this checkout)")
    args = ap.parse_args(argv)
    root: Path = args.root
    docs: dict[str, str] = {}
    for name in (REGISTER, CHECKLIST):
        p = root / name
        if not p.is_file():
            print(f"{name}: missing", file=sys.stderr)
            return 1
        docs[name] = p.read_text()
    report = check_documents(docs, root, declared=declared_settings(), cli=cli_commands())
    if report.problems:
        print(f"{len(report.problems)} problem(s):", file=sys.stderr)
        for problem in report.problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    rows = sum(report.counts.values())
    summary = ", ".join(f"{report.counts[s]} {s}" for s in STATUSES)
    print(f"register: {rows} rows ({summary}); every Appendix A and flagged item present; cited files, variables and commands exist")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
