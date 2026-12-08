// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import {
  renderSafeMarkdown,
  safeImage,
  safeLink,
  sanitizeHtml,
} from "../safe-markdown";

/** Parse the output and assert on the real DOM, not on strings. */
function dom(html: string) {
  const d = document.createElement("div");
  d.innerHTML = html;
  return d;
}

const BAD_TAGS = "script, iframe, object, embed, svg, style, form, link, meta, base, video, audio, math, input, button";

const CORPUS: [string, string][] = [
  ["script tag", "<script>alert(1)</script>hello"],
  ["script in markdown paragraph", "text <script src=//evil></script>"],
  ["img onerror", '<img src=x onerror="alert(1)">'],
  ["img onerror in markdown", "![a](x\" onerror=\"alert(1))"],
  ["javascript: link", "[x](javascript:alert(1))"],
  ["JaVaScRiPt: link with whitespace", "[x]( JaVaScRiPt:alert(1) )"],
  ["entity-encoded javascript link", "[x](&#106;avascript:alert(1))"],
  ["data: link", "[x](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)"],
  ["data: image", "![x](data:image/svg+xml;base64,PHN2Zy8+)"],
  ["http image (not https)", "![x](http://evil.example/p.png)"],
  ["relative image", "![x](./logo.png)"],
  ["protocol-relative image", "![x](//evil.example/p.png)"],
  ["svg onload", '<svg onload="alert(1)"><circle/></svg>'],
  ["svg in html block", "<svg><script>alert(1)</script></svg>"],
  ["iframe", '<iframe src="https://evil.example"></iframe>'],
  ["iframe srcdoc", '<iframe srcdoc="<script>alert(1)</script>"></iframe>'],
  ["object / embed", '<object data="x"></object><embed src="x">'],
  ["style tag", "<style>body{display:none}</style>"],
  ["style attribute", '<p style="background:url(javascript:alert(1))">x</p>'],
  ["form + button", '<form action="//evil"><button>go</button><input name=a></form>'],
  ["meta refresh", '<meta http-equiv="refresh" content="0;url=//evil">'],
  ["base href", '<base href="//evil.example/">'],
  ["details ontoggle", "<details open ontoggle=alert(1)>x</details>"],
  ["anchor onclick", '<a href="https://ok.example" onclick="alert(1)">x</a>'],
  ["mixed-case tags", "<ScRiPt>alert(1)</ScRiPt><IMG SRC=x ONERROR=alert(1)>"],
  ["nested/broken markup", "<<script>script>alert(1)<</script>/script>"],
  ["noscript mXSS", "<noscript><p title=\"</noscript><img src=x onerror=alert(1)>\">"],
  ["template", "<template><script>alert(1)</script></template>"],
  ["math", "<math><mi xlink:href=javascript:alert(1)>x</mi></math>"],
  ["link title injection", '[x](https://ok.example "t\\" onmouseover=\\"alert(1)")'],
];

describe("README sanitizer: XSS corpus", () => {
  it.each(CORPUS)("%s", (_name, src) => {
    for (const html of [renderSafeMarkdown(src), sanitizeHtml(src)]) {
      const d = dom(html);
      expect(d.querySelectorAll(BAD_TAGS).length).toBe(0);
      for (const el of Array.from(d.querySelectorAll("*"))) {
        for (const a of Array.from(el.attributes)) {
          expect(a.name.startsWith("on")).toBe(false);
          expect(a.name).not.toBe("style");
          expect(a.name).not.toBe("srcdoc");
          if (a.name === "href") expect(/^(https?:|mailto:|#)/i.test(a.value)).toBe(true);
          if (a.name === "src") expect(a.value.startsWith("https://")).toBe(true);
          // no attribute value may carry a script-capable scheme (text that merely mentions one is harmless)
          expect(/^\s*(javascript|vbscript|data):/i.test(a.value)).toBe(false);
        }
      }
    }
  });
});

describe("README rendering keeps what is safe", () => {
  it("renders headings, emphasis, code, lists, tables and https images", () => {
    const html = renderSafeMarkdown(
      "# Title\n\nSome **bold** and `code`.\n\n- a\n- b\n\n| h |\n|---|\n| c |\n\n![logo](https://img.example/a.png)\n",
    );
    const d = dom(html);
    expect(d.querySelector("h1")?.textContent).toBe("Title");
    expect(d.querySelector("strong")?.textContent).toBe("bold");
    expect(d.querySelector("code")?.textContent).toBe("code");
    expect(d.querySelectorAll("li")).toHaveLength(2);
    expect(d.querySelector("table td")?.textContent).toBe("c");
    const img = d.querySelector("img");
    expect(img?.getAttribute("src")).toBe("https://img.example/a.png");
    expect(img?.getAttribute("referrerpolicy")).toBe("no-referrer");
  });
  it("opens links safely and shows raw HTML as text", () => {
    const d = dom(renderSafeMarkdown("[ok](https://ok.example) <b>raw</b>"));
    const a = d.querySelector("a");
    expect(a?.getAttribute("rel")).toContain("noopener");
    expect(a?.getAttribute("target")).toBe("_blank");
    expect(d.querySelector("b")).toBeNull();
    expect(d.textContent).toContain("<b>raw</b>");
  });
  it("replaces a refused image with its alt text", () => {
    expect(dom(renderSafeMarkdown("![a logo](http://x.example/a.png)")).textContent).toContain("a logo");
  });
});

describe("url checks", () => {
  it("safeLink and safeImage", () => {
    expect(safeLink("https://a.b")).toBe("https://a.b");
    expect(safeLink("mailto:a@b.c")).toBe("mailto:a@b.c");
    expect(safeLink("#x")).toBe("#x");
    expect(safeLink("javascript:alert(1)")).toBeNull();
    expect(safeLink("vbscript:x")).toBeNull();
    expect(safeLink("/relative")).toBeNull();
    expect(safeImage("https://a.b/c.png")).toBe("https://a.b/c.png");
    expect(safeImage("http://a.b/c.png")).toBeNull();
    expect(safeImage("data:image/png;base64,AAAA")).toBeNull();
  });
});
