import { describe, expect, it } from "vitest";
import { validateTheme } from "@/lib/extension-themes";
import {
  bridge,
  chordFromVsCode,
  convertSnippet,
  editorLanguage,
  mapVsCodeTheme,
  parseJsonc,
  snippetsFromItem,
  solidHex,
  themeFromItem,
} from "@/lib/vsx-bridge";

const fixture = Object.values(
  import.meta.glob<string>("./fixtures/vscode-dark-theme.jsonc", {
    query: "?raw",
    import: "default",
    eager: true,
  }),
)[0] as string;

describe("convertSnippet (VS Code -> CodeMirror)", () => {
  it("converts tab stops, placeholders, final stop and choices", () => {
    expect(convertSnippet("for $1 in ${2:items}:\n\t$0")).toBe(
      "for ${1} in ${2:items}:\n\t${}",
    );
    expect(convertSnippet("${1|red,green,blue|} and $1")).toBe(
      "${1:red} and ${1}",
    );
    expect(convertSnippet(["def ${1:name}(${2}):", "    ${0:pass}"])).toBe(
      "def ${1:name}(${2}):\n    ${}",
    );
  });
  it("flattens nested placeholders to their default text", () => {
    expect(convertSnippet("${1:foo ${2:bar}}")).toBe("${1:foo bar}");
  });
  it("keeps escaped characters literal and escapes braces for CodeMirror", () => {
    expect(convertSnippet("cost: \\$5 {x}")).toBe("cost: $5 \\{x\\}");
    expect(convertSnippet("a \\\\ b")).toBe("a \\ b");
    expect(convertSnippet("${1:a\\}b}")).toBe("${1:a\\}b}");
  });
  it("resolves known variables and makes unknown ones editable fields", () => {
    expect(convertSnippet("$CURRENT_YEAR")).toBe(
      String(new Date().getFullYear()),
    );
    expect(convertSnippet("${UNKNOWN_THING}")).toBe("${UNKNOWN_THING}");
    expect(convertSnippet("${UNKNOWN:fallback}")).toBe("${fallback}");
  });
  it("drops regex transforms and survives malformed input", () => {
    expect(convertSnippet("${1/(.*)/${1:/upcase}/}")).toBe("${1}");
    expect(() => convertSnippet("${1:unterminated")).not.toThrow();
    expect(() => convertSnippet("$")).not.toThrow();
    expect(convertSnippet("")).toBe("");
  });
});

describe("snippetsFromItem", () => {
  it("reads inlined JSONC content for supported languages only", () => {
    const content = `{ // comment
      "Print": { "prefix": ["pr", "print2"], "body": ["print($1)"], "description": "print" },
    }`;
    const got = snippetsFromItem({
      extension: "a.b",
      language: "python",
      content,
    });
    expect(got.map((s) => s.prefix)).toEqual(["pr", "print2"]);
    expect(got[0]?.body).toBe("print(${1})");
    expect(
      snippetsFromItem({ extension: "a.b", language: "rust", content }),
    ).toEqual([]);
  });
});

describe("parseJsonc", () => {
  it("handles comments inside and outside strings and trailing commas", () => {
    expect(parseJsonc('{"u": "http://x//y", /* c */ "a": [1,2,],}')).toEqual({
      u: "http://x//y",
      a: [1, 2],
    });
  });
});

describe("theme mapping with a real VS Code theme file", () => {
  const theme = parseJsonc(fixture) as Parameters<typeof mapVsCodeTheme>[0];
  const mapped = mapVsCodeTheme(theme, "vs-dark");

  it("maps workbench colours to the allow-listed tokens", () => {
    expect(mapped.uiTheme).toBe("dark");
    expect(mapped.colors.background).toBe("#1e1e1e");
    expect(mapped.colors.foreground).toBe("#d4d4d4");
    expect(mapped.colors.panel).toBe("#252526");
    expect(mapped.colors.divider).toBe("#444444"); // panel.border is translucent, falls back
    expect(mapped.colors.accent).toBe("#0e639c");
    expect(mapped.colors.accentForeground).toBe("#fff");
    expect(mapped.colors.statusError).toBe("#f48771");
    expect(mapped.colors.statusWarn).toBe("#cca700");
    expect(mapped.colors.statusOk).toBe("#23d18b");
    expect(mapped.colors.mutedForeground).toBeUndefined(); // descriptionForeground is translucent
  });
  it("maps token colours by TextMate scope with the most specific rule winning", () => {
    expect(mapped.colors.codeKeyword).toBe("#c586c0");
    expect(mapped.colors.codeString).toBe("#ce9178");
    expect(mapped.colors.codeNumber).toBe("#b5cea8");
    expect(mapped.colors.codeFn).toBe("#dcdcaa");
    expect(mapped.colors.codeType).toBe("#4ec9b0");
    expect(mapped.colors.codeComment).toBe("#6a9955");
    expect(mapped.colors.codeIdent).toBe("#9cdcfe");
    expect(mapped.colors.codePunct).toBe("#d4d4d4");
  });
  it("never yields a non-hex colour (focusBorder 'not-a-colour' is skipped)", () => {
    for (const v of Object.values(mapped.colors))
      expect(v).toMatch(/^#[0-9a-f]{3,6}$/);
  });
  it("passes the existing validator (allow-list and contrast)", () => {
    const item = themeFromItem({
      extension: "a.b",
      id: "night",
      label: "Night",
      uiTheme: "vs-dark",
      content: fixture,
    });
    expect(item).not.toBeNull();
    const r = validateTheme(item as never);
    expect(r.ok).toBe(true);
    if (r.ok) expect(r.theme.vars["--background"]).toMatch(/^\d/);
  });
  it("is refused by the validator when the contrast is too low", () => {
    const bad = mapVsCodeTheme(
      {
        colors: {
          "editor.background": "#222222",
          "editor.foreground": "#252525",
        },
      },
      "vs-dark",
    );
    expect(
      validateTheme({ id: "x", uiTheme: bad.uiTheme, colors: bad.colors }).ok,
    ).toBe(false);
  });
  it("light base from uiTheme or type", () => {
    expect(mapVsCodeTheme({ type: "light" }).uiTheme).toBe("light");
    expect(mapVsCodeTheme({}, "vs").uiTheme).toBe("light");
    expect(mapVsCodeTheme({}, "hc-black").uiTheme).toBe("dark");
  });
  it("solidHex keeps opaque alpha and drops translucent", () => {
    expect(solidHex("#ABC")).toBe("#abc");
    expect(solidHex("#aabbccff")).toBe("#aabbcc");
    expect(solidHex("#aabbcc80")).toBeNull();
    expect(solidHex("red")).toBeNull();
  });
});

describe("keybindings and languages", () => {
  it("converts chords and refuses two-step ones", () => {
    expect(chordFromVsCode("ctrl+shift+p")).toBe("Mod+Shift+P");
    expect(chordFromVsCode("cmd+alt+left")).toBe("Mod+Alt+ArrowLeft");
    expect(chordFromVsCode("f5")).toBe("F5");
    expect(chordFromVsCode("ctrl+k ctrl+c")).toBeNull();
    expect(chordFromVsCode("")).toBeNull();
  });
  it("maps VS Code language ids to the editor's", () => {
    expect(editorLanguage("Python")).toBe("python");
    expect(editorLanguage("openqasm")).toBe("qasm");
    expect(editorLanguage("cpp")).toBeNull();
  });
});

describe("bridge()", () => {
  it("merges commands + keybindings, status items, themes and snippets; skips malformed entries", () => {
    const b = bridge({
      commands: [
        { extension: "a.b", command: "a.run", title: "Run it", category: "A" },
        { extension: "a.b", command: "bad" },
      ],
      keybindings: [{ extension: "a.b", command: "a.run", key: "ctrl+alt+r" }],
      statusBar: [
        { extension: "a.b", id: "s1", text: "ready", command: "a.run" },
        { extension: "a.b" },
      ],
      themes: [
        { extension: "a.b", id: "t", uiTheme: "vs-dark", content: fixture },
        { extension: "a.b", id: "nofile" },
      ],
      snippets: [
        { extension: "a.b", language: "markdown", prefix: "tbl", body: "|$1|" },
      ],
    });
    expect(b.commands).toEqual([
      {
        id: "a.run",
        title: "Run it",
        category: "A",
        extension: "a.b",
        keybinding: "Mod+Alt+R",
      },
    ]);
    expect(b.status).toHaveLength(1);
    expect(b.skippedThemes).toBe(1);
    expect(b.hostItems.map((i) => i.kind).sort()).toEqual([
      "snippets",
      "themes",
    ]);
    expect(bridge(null).commands).toEqual([]);
  });
});
