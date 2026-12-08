#!/usr/bin/env python3
"""External link check of the docs site (standard library only; CI: the docs job).

    python3 scripts/check_links.py --external          # every http(s) link in the published docs
    python3 scripts/check_links.py --external --strict # also fail on links that could not be checked

Internal links and ``#anchors`` are checked by the docs build itself (``vitepress build``:
dead pages by VitePress, anchors by ``docs/.vitepress/linkcheck.mts``), on every build.

**The rule for external links.** Each URL is fetched (HEAD, then GET if HEAD is refused) up to
``--tries`` times (default 3) with a growing pause between tries. A link **fails** only on a
definite answer that the page is gone: HTTP 404 or 410 on every try. Anything else that is not a
success (timeouts, connection and DNS errors, 429, 5xx, 401/403 from sites that refuse robots) is a
**warning**: it is reported, and does not fail the run, because a flaky network or a site's bot
filter must not turn the build red. ``--strict`` turns warnings into failures (for a manual
check). Links to the local platform (``localhost``, ``127.0.0.1``, ``*.localhost``,
``*.internal``, single-label container names such as ``http://api:8000``) and example domains
(``example.com``/``.org``/``.net``) are not fetched. Neither is a URL in an inline code span
(`` `https://fonts.gstatic.com` ``): code is an origin, an endpoint or a value (a CSP source, a GraphQL
endpoint), not a page to visit; write a page you mean readers to open as a link.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
#: Not published (docs/.vitepress/config.mts srcExclude), plus generated and vendored folders.
EXCLUDE = ("node_modules", ".vitepress", "qml_reference", "mascot", "ui_reference", "COMPETITIVE_SCORECARD.md")
URL = re.compile(r"https?://[^\s<>()\"'`\]|]+")
LOCAL = re.compile(r"^https?://(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|[^/:]+\.localhost|[^/:]+\.internal|host\.docker\.internal)(:|/|$)", re.I)
EXAMPLE = re.compile(r"^https?://([^/:]+\.)?example\.(com|org|net)(:|/|$)", re.I)
#: Inline code spans (one or more backticks, closed by the same run).
CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")
TEMPLATED = re.compile(r"[<>{}$]|\.\.\.|…")
GONE = {404, 410}
UA = "Mozilla/5.0 (compatible; qstudio-docs-linkcheck/1.0; +https://github.com/)"


def urls() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for md in sorted(DOCS.rglob("*.md")):
        rel = md.relative_to(DOCS)
        if any(part in EXCLUDE for part in rel.parts) or rel.name in EXCLUDE:
            continue
        for n, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            for raw in URL.findall(CODE_SPAN.sub(" ", line)):
                url = raw.rstrip(".,;:!?*_")
                host = url.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
                if LOCAL.match(url) or EXAMPLE.match(url) or TEMPLATED.search(url) or "." not in host or host.endswith("-"):
                    continue  # local, example, templated, or a container name on a compose network (api:8000)
                found.setdefault(url, []).append(f"docs/{rel}:{n}")
    return found


def fetch(url: str, timeout: float) -> int | str:
    """The HTTP status, or the error's description."""
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": UA, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return int(r.status)
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in (400, 403, 404, 405, 429, 501):
                continue  # some servers refuse HEAD; ask again with GET
            return int(exc.code)
        except Exception as exc:  # noqa: BLE001 - every network failure is reported as such
            return f"{type(exc).__name__}: {exc}"
    return "no answer"


def check(url: str, tries: int, timeout: float) -> tuple[str, str]:
    """('ok' | 'gone' | 'warn', detail)."""
    results: list[int | str] = []
    for attempt in range(tries):
        res = fetch(url, timeout)
        results.append(res)
        if isinstance(res, int) and res < 400:
            return "ok", str(res)
        if attempt + 1 < tries:
            time.sleep(2 * (attempt + 1))
    if all(isinstance(r, int) and r in GONE for r in results):
        return "gone", f"HTTP {results[-1]} on {tries} tries"
    return "warn", "; ".join(str(r) for r in results)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--external", action="store_true", help="check external http(s) links (the only mode; internal links are checked by the build)")
    ap.add_argument("--strict", action="store_true", help="fail on warnings too")
    ap.add_argument("--tries", type=int, default=3)
    ap.add_argument("--timeout", type=float, default=15.0)
    args = ap.parse_args()
    if not args.external:
        print("Internal links and anchors are checked by `npx vitepress build docs` (docs/.vitepress/linkcheck.mts). Use --external for external links.")
        return 0
    found = urls()
    print(f"checking {len(found)} external URLs ({args.tries} tries each)…", flush=True)
    gone: list[str] = []
    warned: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(check, u, args.tries, args.timeout): u for u in found}
        for fut in concurrent.futures.as_completed(futures):
            url = futures[fut]
            status, detail = fut.result()
            where = ", ".join(found[url][:3]) + (" …" if len(found[url]) > 3 else "")
            if status == "gone":
                gone.append(f"BROKEN  {url}  ({detail})  in {where}")
            elif status == "warn":
                warned.append(f"warning {url}  ({detail})  in {where}")
    for line in sorted(warned) + sorted(gone):
        print(line)
    ok = len(found) - len(gone) - len(warned)
    print(f"external links: {ok} ok, {len(gone)} broken, {len(warned)} could not be confirmed (not failing: network or site policy)")
    if gone or (args.strict and warned):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
