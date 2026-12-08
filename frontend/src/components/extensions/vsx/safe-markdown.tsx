import { renderMarkdown } from "@/lib/notebook/markdown";

/**
 * README and changelog text come from third-party packages, so it is never trusted. Two layers:
 * the notebook's markdown renderer (raw HTML in the source is shown as text; links keep http(s)/mailto/#),
 * then an allow-list pass over the result that rebuilds the tree from known-safe tags and attributes:
 * no script, iframe, object, svg, form, style or `on*` attribute survives; images only load from https.
 */

const ALLOWED = new Set([
  "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote",
  "pre", "code", "em", "strong", "del", "s", "a", "img", "table", "thead", "tbody",
  "tr", "th", "td", "sup", "sub", "kbd", "details", "summary",
]);

/** Dropped with their content (unwrapping them would show script source or markup as text). */
const DROP = new Set([
  "script", "style", "iframe", "frame", "frameset", "object", "embed", "svg", "math",
  "form", "template", "noscript", "link", "meta", "base", "title", "head", "audio",
  "video", "source", "canvas", "applet", "textarea", "select", "button", "input",
]);

const ATTRS: Record<string, string[]> = {
  a: ["href", "title"],
  img: ["src", "alt", "title"],
  td: ["align"],
  th: ["align"],
  ol: ["start"],
};

export function safeLink(href: string): string | null {
  const h = href.trim();
  if (h.startsWith("#")) return h;
  try {
    const u = new URL(h);
    return ["http:", "https:", "mailto:"].includes(u.protocol) ? h : null;
  } catch {
    return null;
  }
}

export function safeImage(src: string): string | null {
  try {
    const u = new URL(src.trim());
    return u.protocol === "https:" ? u.href : null;
  } catch {
    return null;
  }
}

function clean(node: Node, into: Node, doc: Document) {
  for (const child of Array.from(node.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) {
      into.appendChild(doc.createTextNode(child.textContent ?? ""));
      continue;
    }
    if (child.nodeType !== Node.ELEMENT_NODE) continue;
    const el = child as Element;
    const tag = el.tagName.toLowerCase();
    if (DROP.has(tag)) continue;
    if (!ALLOWED.has(tag)) {
      clean(el, into, doc); // unknown tag: keep its text, lose the tag
      continue;
    }
    if (tag === "img") {
      const src = safeImage(el.getAttribute("src") ?? "");
      const alt = el.getAttribute("alt") ?? "";
      if (!src) {
        if (alt) into.appendChild(doc.createTextNode(alt));
        continue;
      }
      const img = doc.createElement("img");
      img.setAttribute("src", src);
      img.setAttribute("alt", alt);
      img.setAttribute("loading", "lazy");
      img.setAttribute("referrerpolicy", "no-referrer");
      into.appendChild(img);
      continue;
    }
    const out = doc.createElement(tag);
    for (const name of ATTRS[tag] ?? []) {
      const v = el.getAttribute(name);
      if (v === null) continue;
      if (name === "href") {
        const safe = safeLink(v);
        if (safe) out.setAttribute("href", safe);
      } else if (name === "align") {
        if (/^(left|right|center)$/i.test(v)) out.setAttribute("align", v.toLowerCase());
      } else if (name === "start") {
        if (/^\d{1,4}$/.test(v)) out.setAttribute("start", v);
      } else out.setAttribute(name, v);
    }
    if (tag === "a" && out.hasAttribute("href")) {
      out.setAttribute("rel", "noopener noreferrer nofollow");
      out.setAttribute("target", "_blank");
    }
    clean(el, out, doc);
    into.appendChild(out);
  }
}

/** Rebuild HTML from the allow-list (needs a DOM: the browser, or jsdom in tests). */
export function sanitizeHtml(html: string): string {
  const doc = new DOMParser().parseFromString(html, "text/html");
  const root = doc.createElement("div");
  clean(doc.body, root, doc);
  return root.innerHTML;
}

/** Markdown from a package -> HTML that is safe to insert. Never throws. */
export function renderSafeMarkdown(source: string): string {
  try {
    return sanitizeHtml(renderMarkdown(source));
  } catch {
    return "";
  }
}

export function SafeMarkdown({
  source,
  empty,
}: {
  source: string | null | undefined;
  empty: string;
}) {
  if (!source?.trim())
    return <p className="text-[13px] text-muted-foreground">{empty}</p>;
  return (
    <div
      className="vsx-markdown text-[13px] leading-relaxed text-foreground [&_a]:text-accent [&_a]:underline [&_blockquote]:border-l-2 [&_blockquote]:border-divider [&_blockquote]:pl-3 [&_code]:rounded [&_code]:bg-panel [&_code]:px-1 [&_code]:font-mono [&_h1]:mb-2 [&_h1]:mt-4 [&_h1]:text-[18px] [&_h1]:font-semibold [&_h2]:mb-2 [&_h2]:mt-4 [&_h2]:text-[15px] [&_h2]:font-semibold [&_h3]:mt-3 [&_h3]:font-semibold [&_img]:max-w-full [&_li]:ml-5 [&_ol]:list-decimal [&_p]:my-2 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-panel [&_pre]:p-3 [&_table]:border-collapse [&_td]:border [&_td]:border-divider [&_td]:px-2 [&_th]:border [&_th]:border-divider [&_th]:px-2 [&_ul]:list-disc"
      // biome-ignore lint/security/noDangerouslySetInnerHtml: rebuilt from an allow-list by sanitizeHtml
      dangerouslySetInnerHTML={{ __html: renderSafeMarkdown(source) }}
    />
  );
}
