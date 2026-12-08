import { headings, renderMarkdown, safeHref } from "@/lib/notebook/markdown";
import { describe, expect, it } from "vitest";

describe("Text cell markdown", () => {
  it("renders ordinary markdown", () => {
    const html = renderMarkdown("# Title\n\nSome **bold** and `code`.");
    expect(html).toContain("<h1>Title</h1>");
    expect(html).toContain("<strong>bold</strong>");
    expect(html).toContain("<code>code</code>");
  });

  it("shows raw HTML as text", () => {
    const html = renderMarkdown(
      '<img src=x onerror="alert(1)"><script>x</script>',
    );
    expect(html).not.toContain("<img");
    expect(html).not.toContain("<script");
    expect(html).toContain("&lt;script&gt;");
  });

  it("keeps only safe link targets", () => {
    expect(renderMarkdown("[a](javascript:alert(1))")).not.toContain("href");
    expect(renderMarkdown("[a](https://example.org)")).toContain(
      'href="https://example.org"',
    );
    expect(safeHref("data:text/html,x")).toBeNull();
    expect(safeHref("#top")).toBe("#top");
    expect(renderMarkdown("![x](javascript:alert(1))")).not.toContain("<img");
  });

  it("finds headings outside code fences", () => {
    expect(headings("# One\n```\n# not\n```\n## Two ##")).toEqual([
      { level: 1, text: "One" },
      { level: 2, text: "Two" },
    ]);
  });
});
