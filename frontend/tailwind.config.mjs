import { fontFamily } from "tailwindcss/defaultTheme";
import plugin from "tailwindcss/plugin";

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-sans)", ...fontFamily.sans],
        mono: ["var(--font-mono)", ...fontFamily.mono],
        chivo: ["var(--font-chivo)", ...fontFamily.sans],
      },
      // Semantic type scale, ported from the previous Studio. Use these rather
      // than ad-hoc text-[NNpx].
      fontSize: {
        xxs: "11px",
        mmd: "13px",
        display: ["34px", { lineHeight: "1.1", fontWeight: "700" }],
        "heading-1": ["28px", { lineHeight: "1.15", fontWeight: "600" }],
        "heading-2": ["22px", { lineHeight: "1.2", fontWeight: "600" }],
        "heading-3": ["18px", { lineHeight: "1.3", fontWeight: "600" }],
        title: ["15px", { lineHeight: "1.4", fontWeight: "600" }],
        body: ["14px", { lineHeight: "1.5", fontWeight: "400" }],
        "body-sm": ["13px", { lineHeight: "1.5", fontWeight: "400" }],
        caption: ["12px", { lineHeight: "1.4", fontWeight: "400" }],
      },
      colors: {
        background: "hsl(var(--background) / <alpha-value>)",
        foreground: "hsl(var(--foreground) / <alpha-value>)",
        // Surfaces. Structure comes from these steps, not from borders.
        panel: "hsl(var(--panel) / <alpha-value>)",
        "panel-raised": "hsl(var(--panel-raised) / <alpha-value>)",
        "tab-active": "hsl(var(--tab-active) / <alpha-value>)",
        divider: "hsl(var(--divider) / <alpha-value>)",
        "window-rim": "hsl(var(--window-rim) / <alpha-value>)",
        muted: {
          DEFAULT: "hsl(var(--panel-raised) / <alpha-value>)",
          foreground: "hsl(var(--muted-foreground) / <alpha-value>)",
        },
        faint: "hsl(var(--faint-foreground) / <alpha-value>)",
        rail: {
          active: "hsl(var(--rail-active) / <alpha-value>)",
          "active-foreground": "hsl(var(--rail-active-foreground) / <alpha-value>)",
        },
        ring: "hsl(var(--ring) / <alpha-value>)",
        // White in the dark theme, black in the light one: translucent
        // highlights and hairlines (ring-ink/10, bg-ink/[0.06]) in both.
        ink: "rgb(var(--ink) / <alpha-value>)",
        // States, always beside an icon or a label (never colour alone).
        status: {
          ok: "hsl(var(--status-ok) / <alpha-value>)",
          warn: "hsl(var(--status-warn) / <alpha-value>)",
          error: "hsl(var(--status-error) / <alpha-value>)",
          "error-foreground": "hsl(var(--status-error-foreground) / <alpha-value>)",
        },
        // The one accent of the desktop surfaces (Settings, Extensions, updates, splash): docs/DESIGN.md.
        accent: {
          DEFAULT: "hsl(var(--accent) / <alpha-value>)",
          foreground: "hsl(var(--accent-foreground) / <alpha-value>)",
        },
        "accent-run": {
          DEFAULT: "hsl(var(--accent-run) / <alpha-value>)",
          foreground: "hsl(var(--accent-run-foreground) / <alpha-value>)",
        },
        // Syntax palette: one set per theme (index.css).
        code: {
          keyword: "rgb(var(--code-keyword) / <alpha-value>)",
          string: "rgb(var(--code-string) / <alpha-value>)",
          number: "rgb(var(--code-number) / <alpha-value>)",
          fn: "rgb(var(--code-fn) / <alpha-value>)",
          type: "rgb(var(--code-type) / <alpha-value>)",
          comment: "rgb(var(--code-comment) / <alpha-value>)",
          ident: "rgb(var(--code-ident) / <alpha-value>)",
          punct: "rgb(var(--code-punct) / <alpha-value>)",
        },
        // Flow port / node category colours. One accent per node category —
        // the node's chip, its handles and its selected ring all share it.
        port: {
          qubits: "#3FC1C9",
          params: "#E0A33B",
          operator: "#B5B6E3",
          classical: "#4B9FE1",
          result: "#C77DBB",
          any: "#8A8A8A",
        },
        // Template categories on the start screen: one hue per category, always beside the
        // category's name (never colour alone). Five are the port hues; the last two are this
        // palette's own (components/welcome/start-templates.tsx, CATEGORY_HUE).
        category: {
          algorithms: "#3FC1C9",
          states: "#4B9FE1",
          arithmetic: "#B5B6E3",
          ml: "#C77DBB",
          chemistry: "#8BD17C",
          optimisation: "#E0A33B",
          physics: "#E8866B",
        },
        // File-type glyph colours, mirroring the target's coloured icons.
        filetype: {
          qasm: "#3FC1C9",
          py: "#4B8BBE",
          toml: "#E44B37",
          json: "#E0A33B",
          yml: "#4B9FE1",
          md: "#9AA0A6",
          folder: "#9A9A9A",
        },
      },
      borderRadius: {
        lg: "var(--radius)",
        md: "calc(var(--radius) - 2px)",
        sm: "calc(var(--radius) - 4px)",
      },
      boxShadow: {
        overlay: "var(--shadow-overlay)",
      },
      spacing: {
        rail: "var(--rail-width)",
        topbar: "var(--topbar-height)",
        tabstrip: "var(--tabstrip-height)",
        statusbar: "var(--statusbar-height)",
        "tree-row": "var(--tree-row-height)",
        "code-line": "var(--code-line-height)",
      },
      borderWidth: { 1.5: "1.5px" },
      transitionTimingFunction: {
        // The shell's single easing curve.
        shell: "cubic-bezier(0.22, 1, 0.36, 1)",
      },
      keyframes: {
        "rise-in": {
          from: { opacity: "0", transform: "translateY(8px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "fade-in": { from: { opacity: "0" }, to: { opacity: "1" } },
        // Batteries: a small burst on a cache hit, a gift card arriving, the
        // animated profile ring. All are used behind motion-safe: only.
        spark: {
          "0%": { opacity: "0", transform: "scale(0.4) rotate(0deg)" },
          "40%": { opacity: "1", transform: "scale(1.15) rotate(20deg)" },
          "100%": { opacity: "0", transform: "scale(1.6) rotate(45deg)" },
        },
        "gift-in": {
          from: { opacity: "0", transform: "translateY(24px) scale(0.92) rotate(-3deg)" },
          to: { opacity: "1", transform: "translateY(0) scale(1) rotate(0deg)" },
        },
        "ring-spin": { to: { transform: "rotate(360deg)" } },
        "cell-fill": { from: { transform: "scaleY(0)" }, to: { transform: "scaleY(var(--fill, 1))" } },
        // Results arriving: a bar grows to its length (a transform, composited).
        "grow-x": { from: { transform: "scaleX(0)" }, to: { transform: "scaleX(1)" } },
      },
      animation: {
        "rise-in": "rise-in 320ms cubic-bezier(0.22, 1, 0.36, 1) both",
        "fade-in": "fade-in 240ms cubic-bezier(0.22, 1, 0.36, 1) both",
        spark: "spark 700ms cubic-bezier(0.22, 1, 0.36, 1) both",
        "gift-in": "gift-in 420ms cubic-bezier(0.22, 1, 0.36, 1) both",
        "ring-spin": "ring-spin 6s linear infinite",
        "cell-fill": "cell-fill 600ms cubic-bezier(0.22, 1, 0.36, 1) both",
        "grow-x": "grow-x 520ms cubic-bezier(0.22, 1, 0.36, 1) both",
      },
    },
  },
  plugins: [
    require("tailwindcss-animate"),
    plugin(({ addUtilities }) => {
      addUtilities({
        ".scrollbar-hide": {
          "-ms-overflow-style": "none",
          "scrollbar-width": "none",
          "&::-webkit-scrollbar": { display: "none" },
        },
        // `--hairline` and `--border` were never defined in index.css, so the
        // thumb resolved to an invalid colour and every custom scrollbar in
        // the app was invisible. These two exist.
        ".custom-scroll": {
          "&::-webkit-scrollbar": { width: "8px", height: "8px" },
          "&::-webkit-scrollbar-track": { background: "transparent" },
          "&::-webkit-scrollbar-thumb": {
            "background-color": "hsl(var(--panel-raised) / <alpha-value>)",
            "border-radius": "9999px",
          },
          "&::-webkit-scrollbar-thumb:hover": {
            "background-color": "hsl(var(--tab-active) / <alpha-value>)",
          },
        },
        ".gutter-stable": { "scrollbar-gutter": "stable" },
      });
    }),
  ],
};
