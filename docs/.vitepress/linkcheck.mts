// Internal link and anchor check, run at the end of every `vitepress build`.
//
// VitePress itself fails the build on a link to a page that does not exist
// (`ignoreDeadLinks` only exempts http://localhost URLs, which point at a
// locally running platform). It does not check `#anchors`. This hook reads the
// built HTML: every same-site link must resolve to a built page or file, and
// every `#fragment` must be an `id` on the target page. A broken one fails the
// build with the page it is on. External links are checked separately
// (scripts/check_links.py --external), because the network is not reliable in
// a build.
import { readFileSync, readdirSync, statSync, existsSync } from "node:fs";
import { join, relative, posix } from "node:path";
import type { SiteConfig } from "vitepress";

function htmlFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) out.push(...htmlFiles(p));
    else if (name.endsWith(".html")) out.push(p);
  }
  return out;
}

function decode(s: string): string {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

/** Unescape the HTML entities VitePress writes into attribute values. */
function unescape(s: string): string {
  return s.replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">");
}

export function checkLinks(site: SiteConfig): void {
  const out = site.outDir;
  const base = site.site.base || "/";
  const files = htmlFiles(out);
  const ids = new Map<string, Set<string>>();
  for (const f of files) {
    const html = readFileSync(f, "utf8");
    const set = new Set<string>();
    for (const m of html.matchAll(/\sid="([^"]+)"/g)) set.add(decode(unescape(m[1])));
    ids.set(f, set);
  }
  const resolvePage = (path: string): string | null => {
    const clean = path.replace(/\/+$/, "") || "/";
    const candidates = clean === "/" ? ["index.html"] : [`${clean}.html`, `${clean}/index.html`, clean];
    for (const c of candidates) {
      const p = join(out, c);
      if (existsSync(p) && statSync(p).isFile()) return p;
    }
    return null;
  };
  const broken: string[] = [];
  for (const f of files) {
    if (f.endsWith("404.html")) continue;
    const html = readFileSync(f, "utf8");
    // Only the page's own content: the theme's nav, sidebar and footer are checked on their own pages too.
    const from = "/" + relative(out, f).replace(/\\/g, "/").replace(/(index)?\.html$/, "");
    for (const m of html.matchAll(/<a\s[^>]*href="([^"]*)"/g)) {
      const raw = unescape(m[1]);
      if (!raw || /^[a-z][a-z0-9+.-]*:/i.test(raw) || raw.startsWith("//")) continue; // external, mailto:, javascript:
      const [pathPart, frag = ""] = raw.split("#", 2);
      let target: string | null = f;
      if (pathPart) {
        let path = pathPart.split("?")[0];
        if (!path.startsWith("/")) path = posix.join(from.endsWith("/") ? from : posix.dirname(from), path);
        if (base !== "/" && path.startsWith(base)) path = "/" + path.slice(base.length);
        if (path.startsWith("/api/") || path === "/api") continue; // the interactive pages' proxy to a running API
        target = resolvePage(decode(path));
        if (!target) {
          broken.push(`${from}: ${raw} (no such page or file)`);
          continue;
        }
      }
      if (frag && target.endsWith(".html") && !ids.get(target)?.has(decode(frag))) {
        broken.push(`${from}: ${raw} (no #${decode(frag)} on ${"/" + relative(out, target)})`);
      }
    }
  }
  if (broken.length) {
    const list = [...new Set(broken)].sort();
    throw new Error(`${list.length} broken internal link(s) or anchor(s):\n  ${list.join("\n  ")}`);
  }
  console.log(`link check: ${files.length} pages, internal links and anchors OK`);
}

