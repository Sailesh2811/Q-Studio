import { appendFileSync } from "node:fs";
import { type Locator, type Page, expect } from "@playwright/test";

/**
 * The dead-control crawler (Phase 2.5 M9). For one screen it lists every visible button, link, menu item and tab
 * (from the accessibility tree, as a screen reader sees them), clicks each from a freshly set-up screen, and
 * records what the click did. A control passes when it does something a person can observe: the address changes,
 * a dialog, menu or window opens, the accessibility tree changes (a state, a panel, a message), a file is
 * downloaded or text copied, or a request that changes something is sent. A disabled control passes when it says
 * why (a title, an aria-describedby, or a tooltip on hover). Menus and dialogs a click opens are walked too (one
 * level each), so their items are checked the same way.
 */

export type Outcome =
  | "navigation"
  | "popup"
  | "dialog"
  | "menu"
  | "state"
  | "download"
  | "file-picker"
  | "clipboard"
  | "request"
  | "current"
  | "validation"
  | "disabled-explained"
  | "excluded"
  | "repeat"
  | "external"
  | "gone"
  | "dead"
  | "disabled-unexplained"
  | "unnamed";

export type Row = {
  screen: string;
  path: string[];
  role: string;
  name: string;
  outcome: Outcome;
  note?: string;
};

export type Key = {
  role: string;
  name: string;
  nth: number;
  /** The menu or dialog the control is in (opened by the previous step), if any. */
  within?: { role: "menu" | "dialog"; name: string };
};

export type Screen = {
  name: string;
  /** From any state of the app (signed in), bring the page to this screen. */
  setup: (page: Page) => Promise<void>;
  /** Whether the page shows this screen now (cheap; after Escape the crawler sets up again only when not). */
  ready: (page: Page) => Promise<boolean>;
  /** The part of the page whose controls belong to this screen (the chrome is its own screen). */
  scope: (page: Page) => Locator;
  /** Families of controls that differ only by their argument ("Add node X"): two of each are clicked. */
  families?: RegExp[];
  /** Set the screen up again before every click (when one click changes what the next one means). */
  fresh?: boolean;
  /** Controls left out on purpose (destructive or external); each with why. */
  exclude?: { match: RegExp; why: string }[];
};

// Not "option": the options of a native select are chosen through it (and it is not a click target).
const ROLES = "button|link|menuitem|menuitemcheckbox|menuitemradio|tab|switch|checkbox|radio";
const LINE = new RegExp(`^(${ROLES})(?: "((?:[^"\\\\]|\\\\.)*)")?(?=$|[ :\\[])`);

/** Controls everywhere left out: they destroy data or end the session (each was checked by hand, see DEAD_CONTROLS.md). */
export const DESTRUCTIVE: { match: RegExp; why: string }[] = [
  { match: /^(delete|remove|revoke|discard|erase|purge|empty)\b/i, why: "destructive" },
  { match: /\b(delete|remove) (this|forever|permanently)\b/i, why: "destructive" },
  { match: /^move to trash|^trash\b/i, why: "destructive (moves to trash)" },
  { match: /^sign out/i, why: "ends the session" },
  { match: /^close project$/i, why: "leaves the screen under test (checked by a11y.spec.ts)" },
  { match: /^reset\b/i, why: "destructive (resets saved state)" },
];

/** Parse an accessibility snapshot (Playwright's YAML) into its controls, with their nth among equals. */
export function controlsIn(snapshot: string): Key[] {
  const seen = new Map<string, number>();
  const out: Key[] = [];
  for (const raw of snapshot.split("\n")) {
    let line = raw.trim();
    if (!line.startsWith("- ")) continue;
    line = line.slice(2);
    if (line.startsWith("'") && line.includes("'", 1)) line = line.slice(1, line.lastIndexOf("'")).replace(/''/g, "'");
    const m = LINE.exec(line);
    if (!m) continue;
    const role = m[1];
    const name = (m[2] ?? "").replace(/\\(.)/g, "$1");
    const id = `${role}|${name}`;
    const nth = seen.get(id) ?? 0;
    seen.set(id, nth + 1);
    out.push({ role, name, nth });
  }
  return out;
}

/** Lines of the page's accessibility tree that say something (tooltips and live timers left out). */
async function tree(page: Page): Promise<string[]> {
  const snap = await page.locator("body").ariaSnapshot({ timeout: 5000 }).catch(() => "");
  // The canvas's pan and zoom are not in the accessibility tree: their transform stands in for them.
  const view = await page
    .evaluate(() => [...document.querySelectorAll(".react-flow__viewport")].map((v) => (v as HTMLElement).style.transform).join(" "))
    .catch(() => "");
  return `${snap}\ncanvas viewport: ${view}`
    .split("\n")
    .filter((l) => !/\btooltip\b/.test(l))
    .map((l) => l.replace(/\d+(\.\d+)?\s*(ms|s|min|m|h)\b/g, "#").replace(/\d{1,2}:\d{2}(:\d{2})?\s*(AM|PM)?/g, "#"));
}

const sameTree = (a: string[], b: string[], noise: Set<string>) => {
  const fa = a.filter((l) => !noise.has(l));
  const fb = b.filter((l) => !noise.has(l));
  return fa.length === fb.length && fa.every((l, i) => l === fb[i]);
};

/** Records clipboard writes, downloads made from blobs, and windows opened (installed before any page script). */
export async function instrument(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { __matrix: string[] };
    w.__matrix = [];
    const note = (s: string) => w.__matrix.push(s);
    try {
      const clip = navigator.clipboard;
      if (clip) {
        const wt = clip.writeText?.bind(clip);
        clip.writeText = async (t: string) => {
          note("clipboard");
          return wt ? wt(t).catch(() => undefined) : undefined;
        };
        const wr = clip.write?.bind(clip);
        clip.write = async (d: ClipboardItems) => {
          note("clipboard");
          return wr ? wr(d).catch(() => undefined) : undefined;
        };
      }
    } catch {
      /* no clipboard API */
    }
    const exec = document.execCommand.bind(document);
    document.execCommand = (cmd: string, ...rest: unknown[]) => {
      if (cmd === "copy") note("clipboard");
      return exec(cmd, ...(rest as [boolean, string]));
    };
    const click = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function (this: HTMLAnchorElement) {
      if (this.hasAttribute("download")) {
        note("download");
        return;
      }
      return click.call(this);
    };
    const open = window.open;
    window.open = (...args: Parameters<typeof window.open>) => {
      note("popup");
      return open.apply(window, args);
    };
  });
}

/** A cheap fingerprint of every canvas (an animation or a drawing a click starts is not in the tree). */
async function canvases(page: Page): Promise<string> {
  return page
    .evaluate(() =>
      [...document.querySelectorAll("canvas")]
        .map((c) => {
          try {
            const d = (c as HTMLCanvasElement).toDataURL();
            return `${d.length}:${d.slice(-64)}`;
          } catch {
            return "?";
          }
        })
        .join("|"),
    )
    .catch(() => "");
}

/** Where everything is scrolled to, and which element has focus (a jump to another cell moves both). */
async function place(page: Page): Promise<string> {
  return page
    .evaluate(() => {
      let sum = `${window.scrollX},${window.scrollY}`;
      for (const n of document.querySelectorAll("*")) if (n.scrollTop || n.scrollLeft) sum += `|${n.scrollTop},${n.scrollLeft}`;
      return sum;
    })
    .catch(() => "");
}

async function marks(page: Page): Promise<string[]> {
  return page.evaluate(() => (window as unknown as { __matrix?: string[] }).__matrix?.slice() ?? []).catch(() => []);
}

/** A control's name as a pattern that survives counts and times changing ("Workflows 3", "2 min ago"). */
export function loose(name: string): RegExp {
  const esc = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const timeless = esc
    .replace(/(just now|\d+ (s|sec|min|h|hours?|days?) ago)/g, "(just now|\\d+ \\w+ ago)")
    .replace(/\d+/g, "\\d+");
  return new RegExp(`^${timeless}$`);
}

function locate(page: Page, scope: Locator, key: Key): Locator {
  // The menu or dialog the previous step opened: the last one (its accessible name is often computed from the
  // trigger, which a name match would get wrong).
  const base = key.within ? page.getByRole(key.within.role).last() : scope;
  return base.getByRole(key.role as Parameters<Page["getByRole"]>[0], { name: loose(key.name), includeHidden: false }).nth(key.nth);
}

/** Why a disabled control is disabled, as the page says it (or null). */
async function explained(page: Page, el: Locator): Promise<string | null> {
  const said = await el.evaluate((node) => {
    let n: Element | null = node;
    for (let i = 0; n && i < 3; i++, n = n.parentElement) {
      const t = n.getAttribute("title");
      if (t) return t;
      const d = n.getAttribute("aria-describedby");
      if (d) {
        const text = d
          .split(/\s+/)
          .map((id) => document.getElementById(id)?.textContent ?? "")
          .join(" ")
          .trim();
        if (text) return text;
      }
    }
    return null;
  });
  if (said) return said;
  // A tooltip on hover (disabled buttons sit in a span that takes the pointer).
  const box = await el.boundingBox();
  if (box) {
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    const tip = page.getByRole("tooltip");
    const shown = await tip
      .first()
      .waitFor({ state: "visible", timeout: 1500 })
      .then(() => true)
      .catch(() => false);
    if (shown) return (await tip.first().textContent())?.trim() || "tooltip";
  }
  return null;
}

/**
 * Walk one screen. Returns a row per control (and per item of a menu or dialog a control opened).
 * Before each click the screen is restored (Escape, or set up again), so each click starts from the same screen.
 */
/** Set the screen up and let it settle (statuses that fill in after load are not a click's doing). */
async function setUp(page: Page, screen: Screen) {
  await screen.setup(page);
  await page.waitForLoadState("networkidle", { timeout: 1500 }).catch(() => undefined);
  await page.waitForTimeout(600);
}

export async function crawl(page: Page, screen: Screen, opts: { settle?: number; maxDepth?: number } = {}): Promise<Row[]> {
  const settle = opts.settle ?? 450;
  const maxDepth = opts.maxDepth ?? 2;
  const rows: Row[] = [];
  const excludes = [...DESTRUCTIVE, ...(screen.exclude ?? [])];
  const requests: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (r.resourceType() === "document" || /\.(js|css|woff2?|png|svg|webp|json)$/.test(u.pathname)) return;
    if (u.origin !== new URL(page.url()).origin) return;
    requests.push(`${r.method()} ${u.pathname}`);
  });
  let downloads = 0;
  page.on("download", () => {
    downloads += 1;
  });
  let pickers = 0;
  page.on("filechooser", () => {
    pickers += 1;
  });
  let popups = 0;
  page.context().on("page", (p) => {
    popups += 1;
    void p.close().catch(() => undefined);
  });

  if (process.env.MATRIX_DEBUG) appendFileSync(process.env.MATRIX_DEBUG, `== ${screen.name}: setting up\n`);
  await setUp(page, screen);
  if (process.env.MATRIX_DEBUG) appendFileSync(process.env.MATRIX_DEBUG, "   set up\n");
  // A scope can match several elements (the chrome: header, rail, footer): their snapshots in document order.
  const parts = await screen.scope(page).all();
  const top = controlsIn((await Promise.all(parts.map((p) => p.ariaSnapshot({ timeout: 10_000 })))).join("\n"));
  const queue: Key[][] = top.map((k) => [k]);
  const walkedContainers = new Set<string>();
  const familySeen = new Map<string, number>();

  while (queue.length) {
    const path = queue.shift() as Key[];
    const key = path[path.length - 1];
    const label = path.map((k) => `${k.role} "${k.name}"${k.nth ? ` #${k.nth + 1}` : ""}`);
    const t0 = Date.now();
    const row = (outcome: Outcome, note?: string) => {
      rows.push({ screen: screen.name, path: label, role: key.role, name: key.name, outcome, note });
      if (process.env.MATRIX_DEBUG) appendFileSync(process.env.MATRIX_DEBUG, `${`${((Date.now() - t0) / 1000).toFixed(1)}s ${label.join(" > ")} → ${outcome} ${note ?? ""}`.slice(0, 200)}\n`);
    };
    if (!key.name) {
      row("unnamed", "no accessible name");
      continue;
    }
    // A control repeated down a list (each row's Results, each cell's Run) is clicked twice, not N times.
    const fam = screen.families?.find((f) => f.test(key.name));
    const famKey = fam ? `${label.slice(0, -1).join(">")}|${fam.source}` : null;
    if (famKey) familySeen.set(famKey, (familySeen.get(famKey) ?? 0) + 1);
    if (key.nth >= 2 || (famKey && (familySeen.get(famKey) ?? 0) > 2)) {
      row("repeat", fam ? `the same command as the first two of its family (${fam.source})` : "the same control as #1 and #2 on another row");
      continue;
    }
    const ex = excludes.find((e) => e.match.test(key.name));
    if (ex) {
      row("excluded", ex.why);
      continue;
    }
    // Back to the screen (Escape closes what the last click opened; set up again when that is not enough, or
    // when the control is not there any more), then the steps that lead to it (opening its menu or dialog).
    const reach = async (fresh: boolean) => {
      if (fresh) await setUp(page, screen);
      for (const step of path.slice(0, -1)) {
        const s = locate(page, screen.scope(page), step);
        if (!(await s.isVisible().catch(() => false))) return false;
        if (!(await s.click({ timeout: 3000 }).then(() => true).catch(() => false))) return false;
        await page.waitForTimeout(settle);
      }
      return locate(page, screen.scope(page), key).isVisible().catch(() => false);
    };
    await page.keyboard.press("Escape").catch(() => undefined);
    await page.keyboard.press("Escape").catch(() => undefined);
    const stale =
      screen.fresh ||
      (await page.getByRole("dialog").count()) > 0 ||
      (await page.getByRole("menu").count()) > 0 ||
      !(await screen.ready(page).catch(() => false));
    if (!(await reach(stale)) && (stale || !(await reach(true)))) {
      row("gone", "not visible after setting the screen up again");
      continue;
    }
    const el = locate(page, screen.scope(page), key);
    if (key.role === "link") {
      const href = await el.getAttribute("href");
      const target = await el.getAttribute("target");
      if (href && /^https?:/.test(href) && new URL(href).origin !== new URL(page.url()).origin) {
        row("external", href);
        continue;
      }
      if (href && target === "_blank") {
        row("external", `opens ${href} in a new tab`);
        continue;
      }
    }
    const disabled = await el.evaluate((n) => (n as HTMLButtonElement).disabled === true || n.getAttribute("aria-disabled") === "true");
    if (disabled) {
      const why = await explained(page, el);
      row(why ? "disabled-explained" : "disabled-unexplained", why ?? "disabled with no title, description or tooltip");
      continue;
    }
    // What the page looks like when nothing is clicked (lines that change by themselves are noise).
    await page.mouse.move(1, 1);
    const a = await tree(page);
    await page.waitForTimeout(200);
    const b = await tree(page);
    const noise = new Set([...a.filter((l) => !b.includes(l)), ...b.filter((l) => !a.includes(l))]);
    const url = page.url();
    const req0 = requests.length;
    const dl0 = downloads;
    const pop0 = popups;
    const pick0 = pickers;
    const mk0 = (await marks(page)).length;
    const menus0 = await page.getByRole("menu").count();
    const canvas0 = await canvases(page);
    const place0 = await place(page);
    await page.waitForTimeout(150);
    // A canvas that redraws by itself (an idle animation) says nothing about the click.
    const canvasQuiet = (await canvases(page)) === canvas0;
    const dialogs0 = await page.getByRole("dialog").count();
    const current = await el.evaluate(
      (n) =>
        n.getAttribute("aria-pressed") === "true" ||
        n.getAttribute("aria-selected") === "true" ||
        n.getAttribute("aria-checked") === "true" ||
        (n instanceof HTMLInputElement && n.type === "radio" && n.checked) ||
        (n.getAttribute("aria-current") ?? "false") !== "false",
    );
    // A visually hidden input (a styled radio) is clicked through its label, as a person does.
    const hidden = await el.evaluate((n) => n instanceof HTMLInputElement && !!n.labels?.length && n.getBoundingClientRect().width < 3);
    const target = hidden ? el.locator("xpath=ancestor::label[1]") : el;
    const clicked = await target
      .click({ timeout: 3000 })
      .then(() => true)
      .catch(async () => target.click({ timeout: 2000, force: true }).then(() => true).catch(() => false));
    if (!clicked) {
      row("dead", "could not be clicked (covered or detached)");
      continue;
    }
    await page.waitForTimeout(settle);
    await page.mouse.move(1, 1);
    const after = await tree(page);
    const mk = (await marks(page)).slice(mk0);
    const newReq = requests.slice(req0).filter((r) => !r.startsWith("GET ") || !requests.slice(0, req0).includes(r));
    let outcome: Outcome | null = null;
    let note: string | undefined;
    if (page.url() !== url) {
      outcome = "navigation";
      note = page.url().replace(/^https?:\/\/[^/]+/, "");
    } else if (popups > pop0 || mk.includes("popup")) outcome = "popup";
    else if (pickers > pick0) outcome = "file-picker";
    else if (downloads > dl0 || mk.includes("download")) outcome = "download";
    else if (mk.includes("clipboard")) outcome = "clipboard";
    else if ((await page.getByRole("dialog").count()) > dialogs0) outcome = "dialog";
    else if ((await page.getByRole("menu").count()) > menus0) outcome = "menu";
    else if (!sameTree(b, after, noise)) {
      outcome = "state";
      const gone = b.filter((l) => !after.includes(l) && !noise.has(l));
      const added = after.filter((l) => !b.includes(l) && !noise.has(l));
      note = [...added.slice(0, 2).map((l) => `+${l.trim()}`), ...gone.slice(0, 1).map((l) => `-${l.trim()}`)].join(" ").slice(0, 160);
    } else if (newReq.length) {
      outcome = "request";
      note = newReq.slice(0, 2).join(", ");
    }
    if (!outcome) {
      // A submit with a required field empty: the browser shows its own message on the focused field.
      const invalid = await page.evaluate(() => {
        const a = document.activeElement as HTMLInputElement | null;
        return !!a && typeof a.checkValidity === "function" && !a.checkValidity() ? a.validationMessage : null;
      });
      if (invalid) {
        outcome = "validation";
        note = invalid;
      }
    }
    if (!outcome && (await place(page)) !== place0) {
      outcome = "state";
      note = "scrolled to or focused another part of the page";
    }
    if (!outcome) {
      // Focus moved somewhere other than the control itself (a jump to a cell, a field opened for typing).
      const self = await el
        .evaluate((n) => {
          const a = document.activeElement;
          return !!a && (n === a || n.contains(a) || (n instanceof HTMLInputElement && [...(n.labels ?? [])].some((l) => l.contains(a))));
        })
        .catch(() => true);
      const moved = self
        ? null
        : await page.evaluate(() => {
            const a = document.activeElement;
            return a && a !== document.body && !a.matches("button, a, [role=menuitem], [role=tab]") ? a.tagName : null;
          });
      if (moved) {
        outcome = "state";
        note = `moved focus to ${moved.toLowerCase()}`;
      }
    }
    if (!outcome && canvasQuiet && (await canvases(page)) !== canvas0) {
      outcome = "state";
      note = "a canvas redrew (an animation or drawing)";
    }
    if (!outcome && current) {
      row("current", "already the selected option: clicking it again changes nothing, by design");
      continue;
    }
    if (!outcome) {
      row("dead", "no navigation, dialog, menu, tree change, download, copy or request");
      continue;
    }
    row(outcome, note);
    // Walk what the click opened (a menu's items, a dialog's controls), once per container.
    if ((outcome === "menu" || outcome === "dialog") && path.length < maxDepth) {
      const role = outcome;
      const box = page.getByRole(role).last();
      const name = (await box.getAttribute("aria-label")) ?? (await box.evaluate((n) => {
        const id = n.getAttribute("aria-labelledby");
        return id ? (document.getElementById(id)?.textContent ?? "").trim() : "";
      }));
      const cid = `${role}|${name}|${key.name}`;
      if (!walkedContainers.has(cid)) {
        walkedContainers.add(cid);
        const inner = controlsIn(await box.ariaSnapshot({ timeout: 5000 }).catch(() => ""));
        // A long list in a menu or dialog (every node in the picker) is sampled: its first 6 items are clicked.
        const SAMPLE = 6;
        inner.forEach((k, i) => {
          if (inner.length > 24 && i >= SAMPLE)
            rows.push({
              screen: screen.name,
              path: [...label, `${k.role} "${k.name}"`],
              role: k.role,
              name: k.name,
              outcome: "repeat",
              note: `one of ${inner.length} items in the same list; the first ${SAMPLE} were clicked`,
            });
          else queue.push([...path, { ...k, within: { role, name } }]);
        });
      }
    }
  }
  return rows;
}

/** The rows that fail the matrix. */
export function failures(rows: Row[]): Row[] {
  return rows.filter((r) => r.outcome === "dead" || r.outcome === "disabled-unexplained" || r.outcome === "unnamed");
}

export async function expectNoDeadControls(rows: Row[], allowed: RegExp[] = []) {
  const bad = failures(rows).filter((r) => !allowed.some((a) => a.test(`${r.screen}: ${r.path.join(" > ")}`)));
  expect.soft(bad.map((r) => `${r.screen}: ${r.path.join(" > ")} → ${r.outcome} (${r.note ?? ""})`)).toEqual([]);
}
