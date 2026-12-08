"""Persona walkthroughs in a real browser (docs/CUSTOMERS.md), timed step by step.

    uv run --no-project --with playwright==1.58.0 python bench/state/walkthrough.py \
        --platform http://localhost:8080 --chrome <path to chrome> --shots <dir>

Each persona is a fresh dev account doing its core task through the UI only.
Every step records its wall time and either "ok", or the error and a
screenshot. A failed step does not stop the persona; later steps record
whether they could still be done. Results: bench/state/results/walkthroughs.json.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
RESULTS: dict[str, list[dict[str, Any]]] = {}


class Walk:
    def __init__(self, page: Page, persona: str, shots: Path) -> None:
        self.pg, self.persona, self.shots = page, persona, shots
        self.steps: list[dict[str, Any]] = RESULTS.setdefault(persona, [])
        self.errors: list[str] = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))

    def step(self, name: str, fn: Callable[[], Any]) -> Any:
        t0 = time.perf_counter()
        row: dict[str, Any] = {"step": name}
        try:
            out = fn()
            row.update(ok=True, note=str(out)[:300] if out is not None else "")
        except Exception as exc:  # recorded, never hidden
            shot = self.shots / f"{self.persona}-{len(self.steps):02d}.png"
            self.pg.screenshot(path=str(shot))
            row.update(ok=False, note=f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}", screenshot=shot.name)
            out = None
        row["s"] = round(time.perf_counter() - t0, 2)
        if self.errors:
            row["page_errors"] = self.errors[:]
            self.errors.clear()
        self.steps.append(row)
        print(f"  [{self.persona}] {'ok ' if row['ok'] else 'ERR'} {row['s']:6.2f}s {name}: {row['note'][:140]}", flush=True)
        return out

    def body(self) -> str:
        return self.pg.locator("body").inner_text()

    def sign_in(self, email: str, project: str) -> None:
        pg = self.pg
        pg.get_by_label("Email").fill(email)
        pg.get_by_role("button", name="Sign in").click()
        pg.get_by_role("button", name="Create a Project").click()
        pg.get_by_label("Project name").fill(project)
        pg.keyboard.press("Enter")
        pg.get_by_role("tablist", name="Workflow views").wait_for()

    def open_example(self, label: str) -> None:
        self.pg.get_by_role("button", name=f"{label} example").click()
        self.pg.get_by_role("tab", name="Build").wait_for()

    def run(self, timeout: float = 120_000) -> str:
        pg = self.pg
        pg.get_by_role("tab", name="Run").click()
        pg.get_by_role("button", name="Run workflow").click()
        pg.get_by_text(re.compile("View results|Run failed|failed")).first.wait_for(timeout=timeout)
        return "succeeded" if "View results" in self.body() else "failed"

    def file_menu(self, item: str) -> None:
        self.pg.get_by_role("button", name="File", exact=True).click()
        self.pg.get_by_role("menuitem", name=item).click()


def share_link(w: Walk) -> str:
    w.file_menu("Share link…")
    box = w.pg.get_by_role("dialog").locator("input")
    box.wait_for()
    link = box.input_value()
    w.pg.keyboard.press("Escape")
    return link


def battery_page(w: Walk, email: str) -> None:
    w.pg.get_by_role("button", name=email).click()
    w.pg.get_by_text("Batteries and usage").click()
    w.pg.get_by_text("Last 30 days").first.wait_for()


def student(w: Walk) -> None:
    pg = w.pg
    w.step("sign in + create project", lambda: w.sign_in("student@example.com", "Learning"))
    w.step("open Grover template", lambda: w.open_example("Grover Search"))
    w.step("run it", w.run)
    w.step("read results", lambda: (pg.get_by_role("button", name="View results").click(), re.search(r"\b101\b", w.body()) is not None)[1])
    w.step("step through in Debug", lambda: (pg.get_by_role("tab", name="Debug").click(), pg.get_by_role("list", name="Steps").wait_for(), pg.get_by_role("button", name=re.compile("^1 ")).click(), re.search(r"After [^\n]*", w.body()).group(0))[-1])

    def change_param() -> str:
        pg.get_by_role("tab", name="Build").click()
        node = pg.locator(".react-flow__node").first
        node.click()
        if pg.get_by_role("button", name="Close inspector").count() == 0:
            node.dblclick()
        if pg.get_by_role("button", name="Close inspector").count() == 0:
            node.click(button="right")
            pg.get_by_text("Settings", exact=True).click()
            how = "right-click → Settings (click and double-click open nothing)"
        else:
            how = "click"
        field = pg.get_by_label("marked", exact=True)
        field.fill("110")
        field.press("Enter")
        return how

    w.step("change a parameter (marked 101 → 110)", change_param)
    w.step("re-run", w.run)
    w.step("new result shows 110", lambda: (pg.get_by_role("button", name="View results").click(), "110" in w.body())[1])


def researcher(w: Walk) -> None:
    pg = w.pg
    w.step("sign in + create project", lambda: w.sign_in("researcher@example.com", "Paper"))
    w.step("open Bell-like template (Bernstein–Vazirani)", lambda: w.open_example("Bernstein–Vazirani"))

    def compare() -> str:
        pg.get_by_role("tab", name="Compare").click()
        pg.get_by_role("button", name=re.compile("^Compare \\d+ backends")).wait_for()
        default = pg.get_by_role("button", name=re.compile("^Compare \\d+ backends")).inner_text()
        for name in ("aer_calibrated", "pennylane_default"):
            box = pg.get_by_role("checkbox", name=name)
            if box.is_checked():
                box.uncheck()
        pg.get_by_role("checkbox", name="aer_noisy").check()
        pg.get_by_role("button", name=re.compile("^Compare \\d+ backends")).click()
        pg.get_by_text(re.compile("total.variation|TVD|distance", re.I)).first.wait_for(timeout=120_000)
        return f"default selection was '{default}'; compared aer_shots vs aer_noisy"

    w.step("compare ideal vs noisy", compare)

    def default_compare() -> str:
        pg.get_by_role("checkbox", name="aer_calibrated").check()
        pg.get_by_role("checkbox", name="pennylane_default").check()
        pg.get_by_role("button", name=re.compile("^Compare \\d+ backends")).click()
        pg.wait_for_timeout(3000)
        m = re.search(r"(Free plan allows[^\n]*|concurren[^\n]*|already queued[^\n]*)", w.body())
        if m:
            raise RuntimeError(f"refused: {m.group(0)}")
        return "accepted"

    w.step("compare with the default 3+ backends on Free", default_compare)
    w.step("run twice for history", lambda: (w.run(), w.run())[1])

    def diff() -> str:
        pg.get_by_role("tab", name="History").click()
        pg.wait_for_timeout(1000)
        boxes = pg.get_by_role("checkbox")
        n = boxes.count()
        if n < 2:
            raise RuntimeError(f"only {n} selectable runs in History")
        boxes.nth(0).check()
        boxes.nth(1).check()
        pg.get_by_text(re.compile(r"^Diff ·")).wait_for()
        return re.search(r"Distributions[^\n]*", w.body()).group(0)

    w.step("diff two runs in History", diff)

    def share() -> str:
        return share_link(w)

    w.step("create share link", share)


def developer(w: Walk) -> None:
    pg = w.pg
    w.step("sign in + create project", lambda: w.sign_in("developer@example.com", "App"))
    w.step("open VQC → Grover template", lambda: w.open_example("VQC → Grover Bridge"))
    w.step("run it", lambda: w.run(timeout=180_000))

    def export(fmt: str) -> str:
        with pg.expect_download(timeout=30_000) as d:
            w.file_menu(fmt)
        name = d.value.suggested_filename
        modal = pg.get_by_role("dialog").count() > 0
        pg.keyboard.press("Escape")
        return name + (" (then a modal 'Downloaded …' dialog must be closed)" if modal else "")

    w.step("export Qiskit script", lambda: export("Export · Qiskit script (.py)"))
    w.step("export notebook", lambda: export("Export · Jupyter notebook (.ipynb)"))

    def deploy() -> str:
        pg.get_by_role("button", name="Deploy", exact=True).first.click()
        pg.locator("form").get_by_role("button", name="Deploy", exact=True).click()
        nav = pg.get_by_role("navigation", name="Instance sections")
        nav.wait_for(timeout=30_000)
        nav.get_by_role("button", name="Deployments").click()
        pg.get_by_text(re.compile("live: version 1|failed:")).first.wait_for(timeout=300_000)
        if "failed:" in w.body():
            raise RuntimeError(re.search(r"failed: [^\n]*", w.body()).group(0))
        return "live"

    w.step("deploy as instance (until live)", deploy)

    def key_and_call() -> str:
        nav = pg.get_by_role("navigation", name="Instance sections")
        nav.get_by_role("button", name="Keys").click()
        pg.get_by_label("Key name").fill("app")
        pg.get_by_role("button", name="Create key").click()
        pg.wait_for_timeout(800)
        key = re.search(r"qsk_[A-Za-z0-9_-]+", w.body()).group(0)
        nav.get_by_role("button", name="Overview").click()
        pg.get_by_label("API key").fill(key)
        pg.get_by_role("button", name=re.compile("^POST")).click()
        pg.get_by_text(re.compile(r"^\d{3} · ")).wait_for(timeout=180_000)
        return re.search(r"\d{3} · [^\n]*", w.body()).group(0)

    w.step("create key and call the API (Try it)", key_and_call)

    def delete() -> str:
        nav = pg.get_by_role("navigation", name="Instance sections")
        nav.get_by_role("button", name="Settings").click()
        pg.once("dialog", lambda d: d.accept())
        pg.get_by_role("button", name="Remove instance").click()
        pg.get_by_role("button", name=re.compile("Remove", re.I)).last.click()
        pg.wait_for_timeout(2000)
        return "deleted"

    w.step("delete the instance", delete)


def enterprise(w: Walk) -> None:
    pg = w.pg
    w.step("sign in + create project", lambda: w.sign_in("admin@example.com", "R&D"))

    def budget() -> str:
        battery_page(w, "admin@example.com")
        f = pg.get_by_label("Org monthly budget in batteries")
        f.fill("0.01")
        pg.get_by_role("button", name="Save", exact=True).click()
        pg.get_by_text("Budget saved.").wait_for()
        return "0.01 saved (0.001 cannot be entered: the field's step is 0.01 and the browser blocks the submit)"

    w.step("set an org monthly budget", budget)

    def blocked() -> str:
        w.open_example("VQE · H₂ molecule")
        pg.get_by_role("tab", name="Run").click()
        for i in range(4):
            label = "Run workflow" if i == 0 else "Recompute anyway"
            btn = pg.get_by_role("button", name=label)
            if btn.count() == 0:
                btn = pg.get_by_role("button", name="Run workflow")
            btn.click()
            pg.wait_for_timeout(3000)
            m = re.search(r"[^\n]*budget[^\n]*", w.body(), re.I)
            if m:
                return f"run {i + 1} refused: {m.group(0)}"
        raise RuntimeError("4 runs of 0.0055 batteries each were not refused by a 0.01 budget")

    w.step("run over budget is blocked with the exact drain", blocked)

    def ledger() -> str:
        battery_page(w, "admin@example.com")
        pg.get_by_text("Table view").click()
        return re.search(r"By backend[^\n]*\n[^\n]*", w.body()).group(0).replace("\n", " | ")

    w.step("ledger answers who spent what", ledger)


def educator(w: Walk) -> None:
    pg = w.pg
    w.step("sign in + create project", lambda: w.sign_in("teacher@example.com", "Class"))

    def make_class() -> str:
        pg.get_by_role("button", name="teacher@example.com").click()
        items = pg.get_by_role("menu").inner_text().replace("\n", " | ")
        pg.keyboard.press("Escape")
        if not re.search("team|class|org", items, re.I):
            raise RuntimeError(f"no way to create a team or class in the UI (user menu: {items})")
        return items

    w.step("create a class workspace", make_class)

    def gift() -> str:
        battery_page(w, "teacher@example.com")
        pg.get_by_label("Recipient email or class").fill("student@example.com")
        pg.get_by_label("Batteries to gift").fill("1")
        pg.get_by_role("button", name="Send gift").click()
        pg.get_by_text(re.compile("^Sent |plan|not ")).first.wait_for()
        return re.search(r"Sent [^\n]*|[^\n]*plan[^\n]*", w.body()).group(0)

    w.step("gift batteries to a student", gift)

    def share_then_fork() -> str:
        w.open_example("Grover Search")
        return share_link(w)

    link = w.step("share a read-only link", share_then_fork)
    if link:
        def fork() -> str:
            ctx = pg.context.browser.new_context(viewport={"width": 1500, "height": 900})
            s = ctx.new_page()
            s.goto(link, wait_until="networkidle")
            if s.get_by_label("Email").count():
                s.get_by_label("Email").fill("student2@example.com")
                s.get_by_role("button", name="Sign in").click()
            s.get_by_role("button", name=re.compile("Fork|Open a copy|Copy to", re.I)).first.click(timeout=15_000)
            s.wait_for_timeout(1500)
            out = "forked" if s.get_by_role("tablist", name="Workflow views").count() else "fork clicked"
            ctx.close()
            return out

        w.step("student opens the link and forks", fork)


PERSONAS = {"student": student, "researcher": researcher, "developer": developer, "enterprise": enterprise, "educator": educator}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", default="http://localhost:8080")
    ap.add_argument("--chrome", required=True)
    ap.add_argument("--shots", default=str(ROOT / "bench/state/results/shots"))
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    shots = Path(a.shots)
    shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=a.chrome)
        for name, fn in PERSONAS.items():
            if a.only and name not in a.only.split(","):
                continue
            ctx = browser.new_context(viewport={"width": 1500, "height": 900}, accept_downloads=True)
            page = ctx.new_page()
            page.set_default_timeout(15_000)
            page.goto(a.platform, wait_until="networkidle")
            t0 = time.perf_counter()
            fn(Walk(page, name, shots))
            RESULTS[name].append({"step": "TOTAL", "ok": all(s["ok"] for s in RESULTS[name]), "s": round(time.perf_counter() - t0, 1), "note": ""})
            ctx.close()
        browser.close()
    out = ROOT / "bench/state/results/walkthroughs.json"
    out.write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False) + "\n")
    print(out)


if __name__ == "__main__":
    main()
