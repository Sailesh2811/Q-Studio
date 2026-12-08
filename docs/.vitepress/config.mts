import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitepress";
import { checkLinks } from "./linkcheck.mts";

// The docs describe the product version in the repository's pyproject.toml (the
// version the in-app docs ship with, since the web image builds them from the
// same checkout). A release tag's docs are built by .github/workflows/docs-release.yml.
// pyproject.toml holds the PEP 440 spelling (0.9.0b1); the docs show the release
// (semantic) spelling the tag and images use (0.9.0-beta.1), as qstudio_api/version.py maps it.
function toRelease(pep440: string): string {
  const m = /^(\d+\.\d+\.\d+)(?:(a|b|rc)(\d+))?$/.exec(pep440);
  if (!m) return pep440;
  if (!m[2]) return m[1];
  const kind: Record<string, string> = { a: "alpha", b: "beta", rc: "rc" };
  return `${m[1]}-${kind[m[2]]}.${m[3]}`;
}
function productVersion(): string {
  try {
    const raw = /^version\s*=\s*"([^"]+)"/m.exec(readFileSync(new URL("../../pyproject.toml", import.meta.url), "utf8"))?.[1];
    return raw ? toRelease(raw) : "unknown";
  } catch {
    return process.env.QSTUDIO_DOCS_VERSION ?? "unknown";
  }
}
const version = process.env.QSTUDIO_DOCS_VERSION ?? productVersion();

// The interactive pages talk to a running API through /api on the docs' own
// origin: `npm run dev` proxies it here (and serve.mjs for `npm run serve`).
const api = process.env.QSTUDIO_API_URL ?? "http://localhost:8000";
const proxy = {
  "/api": {
    target: api,
    ws: true,
    changeOrigin: true,
    rewrite: (path: string) => path.replace(/^\/api/, ""),
  },
};

// Set DOCS_BASE=/qstudio/ when hosting under a sub-path (e.g. GitHub Pages).
const base = process.env.DOCS_BASE ?? "/";

// Two editions. DOCS_EDITION=hosted (the site at studio.qauliumai.com/docs, built by frontend/scripts/build-docs.mjs):
// for people using hosted Studio, without the self-host and laptop-install pages (HOSTED_ONLY_EXCLUDE). The default
// (full) edition is the one the self-hosted web image serves. Internal material (plans, audits, release and operations
// records, threat model, design records: the first part of srcExclude) is never published in either.
const HOSTED = process.env.DOCS_EDITION === "hosted";
const HOSTED_ONLY_EXCLUDE = [
  "deploy/**",
  "guide/self-host.md",
  "guide/local-install.md",
  "guide/deploy.md",
  "guide/databases.md",
  "guide/heater-placement.md",
  "architecture/**",
  "CLASSICAL_CONTRACT.md",
  "reference/configuration.md",
  "reference/cli.md",
  "project/development.md",
  "playground/index.md",
];

const config = defineConfig({
  title: "Qaulium Studio",
  description:
    "Build, compile and run quantum-to-quantum workflows on a visual canvas — Qiskit, PennyLane and IBM Quantum behind one typed graph.",
  base,
  cleanUrls: true,
  // The docs link to the locally running platform (localhost); those are intentional.
  // Links to pages that do not exist fail the build (only http://localhost URLs,
  // which point at a running platform, are exempt); #anchors are checked by
  // linkcheck.mts after the build.
  ignoreDeadLinks: [/^https?:\/\/localhost/],
  buildEnd: checkLinks,
  // Internal documents: kept in the repository, never published with the site (one literal list: the banned-names
  // check reads it). Then, on the hosted edition, the self-host pages.
  srcExclude: ["deploy/**", "guide/deploy.md", "COMPETITIVE_SCORECARD.md", "qml_reference/**", "ui_reference/**", "research/**", "middleware/EVIDENCE_LEDGER.md", "middleware/**", "release/**", "operations/**", "multiphysics/**", "phase2_2/**", "phase2_4/**", "design/**", "AUDIT.md", "BENCHMARKS.md", "build_factory_benchmarks.md", "CUSTOMERS.md", "M2_PLAN.md", "M3_PLAN.md", "M4_PLAN.md", "PLAN.md", "PLAN_1_*.md", "SCALE.md", "STATE_OF_THE_PLATFORM.md", "THREAT_MODEL.md", "TRUTH_AUDIT.md", "menos_issues.md", "architecture/ADMIN_CONTRACT.md", "components/DISCREPANCIES.md", "datasets/LICENSES.md", "project/status.md", "project/notes.md", "deploy/DEPLOY_DIAGNOSIS.md", "deploy/PLAN_1_11.md", "deploy/COMPUTE.md", "deploy/FUNCTIONS.md", "deploy/DATABASES.md", "deploy/STORAGE.md", "deploy/MONITOR.md", "deploy/RELIABILITY.md", "deploy/LICENSE_REVIEW.md", "deploy/S3_COMPATIBILITY.md", "deploy/analysis/**", "deploy/operators/railway.md", "deploy/operators/incidents.md", "deploy/operators/signoff.md", "deploy/operators/readiness.md", "deploy/operators/monitoring.md", "deploy/operators/admin-app.md", "deploy/operators/security.md", ...(HOSTED ? HOSTED_ONLY_EXCLUDE : [])],
  lastUpdated: false,
  markdown: {
    // A link to a page this edition does not publish (internal material, or self-host pages on the hosted edition)
    // keeps its text and loses its link, so no edition links to what it does not publish.
    config: (md) => {
      md.core.ruler.after("inline", "unlink-unpublished", (state) => {
        const from = String((state.env as { relativePath?: string }).relativePath ?? "");
        for (const block of state.tokens) {
          const kids = block.children;
          if (!kids) continue;
          const open: boolean[] = [];
          for (const t of kids) {
            if (t.type === "link_open") {
              const drop = !publishedHref(t.attrGet("href") ?? "", from);
              open.push(drop);
              if (drop) Object.assign(t, { type: "text", tag: "", nesting: 0, content: "", attrs: null });
            } else if (t.type === "link_close" && open.pop()) {
              Object.assign(t, { type: "text", tag: "", nesting: 0, content: "" });
            }
          }
        }
      });
    },
  },
  head: [
    ["link", { rel: "icon", type: "image/svg+xml", href: `${base}favicon.svg` }],
    ["meta", { name: "theme-color", content: "#0a0a0a" }],
    ["link", { rel: "preconnect", href: "https://fonts.googleapis.com" }],
    ["link", { rel: "preconnect", href: "https://fonts.gstatic.com", crossorigin: "" }],
    ["link", { rel: "stylesheet", href: "https://fonts.googleapis.com/css2?family=Inter:wght@100..900&display=swap" }],
  ],
  appearance: "force-dark",
  vite: {
    resolve: {
      // The widgets reuse the canvas's own modules (simulator, QASM writer).
      alias: { "@": fileURLToPath(new URL("../../frontend/src", import.meta.url)) },
    },
    // (`npm run serve` hosts the build with serve.mjs, which proxies the same way.)
    server: { fs: { allow: [".."] }, proxy },
  },
  themeConfig: {
    siteTitle: "Qaulium Studio",
    nav: [
      { text: "Get Started", link: "/guide/getting-started" },
      { text: "Guides", link: "/guide/canvas" },
      { text: "Compilers", link: "/guide/compilers" },
      { text: "Sweeps", link: "/guide/sweeps" },
      { text: "Examples", link: "/tutorials/" },
      { text: "API Reference", link: "/reference/api" },
      { text: "Status", link: "/guide/status" },
      { text: "Troubleshooting", link: "/project/troubleshooting" },
      { text: `v${version}`, link: "/guide/status" },
    ],
    sidebar: [
      {
        text: "Introduction",
        collapsed: false,
        items: [
          { text: "Overview", link: "/" },
          { text: "What is Qaulium Studio?", link: "/guide/what-is-qstudio" },
          { text: "What is in this release", link: "/guide/status" },
          { text: "Core concepts", link: "/guide/concepts" },
          { text: "Tour of the interface", link: "/guide/tour" },
          { text: "Architecture", link: "/architecture/overview" },
        ],
      },
      {
        text: "Get Started",
        collapsed: false,
        items: [
          { text: "Sign in", link: "/guide/sign-in" },
          { text: "Getting started", link: "/guide/getting-started" },
          { text: "Your first workflow", link: "/tutorials/grover" },
          { text: "Code first: Python, files, CLI", link: "/guide/code-first" },
          { text: "Projects and the Project panel", link: "/guide/projects" },
          { text: "Templates", link: "/guide/templates" },
        ],
      },
      {
        text: "Build",
        collapsed: true,
        items: [
          { text: "The canvas", link: "/guide/canvas" },
          { text: "The Code view", link: "/guide/code-view" },
          { text: "Circuit composer", link: "/guide/composer" },
          { text: "Composites", link: "/guide/composites" },
          { text: "Dynamic circuits", link: "/guide/dynamic-circuits" },
          { text: "Datasets", link: "/guide/datasets" },
          { text: "Dataset Marketplace", link: "/guide/marketplace" },
          { text: "Quantum machine learning", link: "/guide/qml" },
          { text: "Data Loader", link: "/guide/data-loading" },
          { text: "Nodes", link: "/reference/nodes" },
          { text: "Library and components", link: "/guide/library" },
          { text: "Multiphysics", link: "/guide/multiphysics" },
        ],
      },
      {
        text: "Run",
        collapsed: true,
        items: [
          { text: "Run and read results", link: "/guide/running" },
          { text: "Runs and the automated pipeline", link: "/guide/pipeline" },
          { text: "Backends and QPUs", link: "/guide/backends" },
          { text: "Hardware runs (IBM Quantum)", link: "/guide/hardware" },
          { text: "Preview, history, compare, debug", link: "/guide/history" },
          { text: "Parameter sweeps", link: "/guide/sweeps" },
          { text: "Heater placement (experimental)", link: "/guide/heater-placement" },
          { text: "Artifacts", link: "/guide/artifacts" },
          { text: "Batteries, plans and perks", link: "/guide/batteries" },
        ],
      },
      {
        text: "Compile and Verify",
        collapsed: true,
        items: [
          { text: "Compilers", link: "/guide/compilers" },
          { text: "Verify, assertions, compile checks", link: "/guide/verify" },
          { text: "Specifications and verification", link: "/guide/specifications" },
          { text: "Error control", link: "/guide/error-control" },
          { text: "Build Factory", link: "/architecture/build-factory" },
          { text: "Compile and execute", link: "/architecture/compile-execute" },
          { text: "IR (qstudio-ir/v0.4)", link: "/reference/ir" },
        ],
      },
      {
        text: "Deploy (laptop install; not in this release on hosted Studio)",
        collapsed: true,
        items: [
          { text: "The deployment platform", link: "/deploy/" },
          { text: "Quickstart (5 minutes)", link: "/deploy/quickstart" },
          { text: "Concepts", link: "/deploy/concepts" },
        ],
      },
      {
        text: "Deploy: services",
        collapsed: true,
        items: [
          { text: "Compute", link: "/deploy/guides/compute" },
          { text: "Functions", link: "/deploy/guides/functions" },
          { text: "Databases", link: "/guide/databases" },
          { text: "Storage", link: "/deploy/guides/storage" },
          { text: "Monitor", link: "/deploy/guides/monitor" },
          { text: "Workflow instances", link: "/guide/deploy" },
        ],
      },
      {
        text: "Deploy: tutorials",
        collapsed: true,
        items: [
          { text: "VQC → Grover as an API", link: "/deploy/tutorials/vqc-grover-api" },
          { text: "Quantum Function on upload", link: "/deploy/tutorials/quantum-function-upload" },
          { text: "Results in PostgreSQL and a bucket", link: "/deploy/tutorials/results-postgres-bucket" },
          { text: "Scale on queue depth", link: "/deploy/tutorials/queue-depth-scaling" },
          { text: "An alarm and a webhook", link: "/deploy/tutorials/alarm-webhook" },
          { text: "Back up and restore a database", link: "/deploy/tutorials/backup-restore" },
          { text: "Promote staging to production", link: "/deploy/tutorials/promote-staging" },
        ],
      },
      {
        text: "Deploy: reference",
        collapsed: true,
        items: [
          { text: "qstudio.deploy.yaml", link: "/deploy/reference/deploy-file" },
          { text: "Limits and quotas", link: "/deploy/reference/limits" },
          { text: "HTTP API", link: "/reference/api" },
          { text: "CLI (qstudio)", link: "/reference/cli" },
          { text: "S3 compatibility", link: "/deploy/S3_COMPATIBILITY" },
          { text: "FAQ", link: "/deploy/reference/faq" },
          { text: "Troubleshooting", link: "/deploy/troubleshooting" },
        ],
      },
      {
        text: "Multiphysics: design records (Phase 2.0)",
        collapsed: true,
        items: [
          { text: "Plan", link: "/multiphysics/PLAN" },
          { text: "Problems", link: "/multiphysics/PROBLEMS" },
          { text: "Sources", link: "/multiphysics/SOURCES" },
          { text: "Verification", link: "/multiphysics/VERIFICATION" },
          { text: "Security review", link: "/multiphysics/SECURITY_REVIEW" },
        ],
      },
      {
        text: "Middleware: design records (Phase 2.3)",
        collapsed: true,
        items: [
          { text: "Plan", link: "/middleware/PLAN" },
          { text: "Verification", link: "/middleware/VERIFICATION" },
          { text: "Benchmarks", link: "/middleware/BENCHMARKS" },
          { text: "Error control", link: "/middleware/ERROR_CONTROL" },
          { text: "Device profiles", link: "/middleware/DEVICE_PROFILES" },
          { text: "Provenance", link: "/middleware/PROVENANCE" },
        ],
      },
      {
        text: "Login, admin, components, datasets: design records (Phase 2.2)",
        collapsed: true,
        items: [
          { text: "Plan", link: "/phase2_2/PLAN" },
          { text: "Admin contract", link: "/architecture/ADMIN_CONTRACT" },
          { text: "Gap update", link: "/phase2_2/GAP_UPDATE" },
          { text: "Component catalog", link: "/components/CATALOG" },
          { text: "Component discrepancies", link: "/components/DISCREPANCIES" },
          { text: "Dataset licences", link: "/datasets/LICENSES" },
        ],
      },
      {
        text: "Operate the platform",
        collapsed: true,
        items: [
          { text: "Deploy to Railway (hosted)", link: "/deploy/operators/railway" },
          { text: "Configuration", link: "/deploy/operators/configuration" },
          { text: "Monitoring and alerts", link: "/deploy/operators/monitoring" },
          { text: "Incident response", link: "/deploy/operators/incidents" },
          { text: "Disaster recovery runbook", link: "/operations/runbooks/disaster-recovery" },
          { text: "Qaulium Admin (separate app)", link: "/deploy/operators/admin-app" },
          { text: "Install and run locally", link: "/guide/local-install" },
          { text: "One machine with Docker Compose", link: "/guide/self-host" },
          { text: "Kubernetes (experimental)", link: "/deploy/operators/kubernetes" },
          { text: "Kubernetes drivers", link: "/deploy/KUBERNETES" },
          { text: "Security hardening and secrets", link: "/deploy/operators/security" },
          { text: "Rotating the master key", link: "/deploy/operators/secret-key-rotation" },
          { text: "Network layout", link: "/deploy/operators/network" },
          { text: "Backup and disaster recovery", link: "/deploy/operators/backup-dr" },
          { text: "Upgrades and rollback", link: "/deploy/operators/upgrades" },
          { text: "Capacity planning", link: "/deploy/operators/capacity" },
          { text: "Public-URL sign-off", link: "/deploy/operators/signoff" },
          { text: "Production readiness", link: "/deploy/operators/readiness" },
        ],
      },
      {
        text: "Deploy: design records",
        collapsed: true,
        items: [
          { text: "Deploy diagnosis", link: "/deploy/DEPLOY_DIAGNOSIS" },
          { text: "Plan: Phase 1.11", link: "/deploy/PLAN_1_11" },
          { text: "Storage", link: "/deploy/STORAGE" },
          { text: "Compute", link: "/deploy/COMPUTE" },
          { text: "Functions", link: "/deploy/FUNCTIONS" },
          { text: "Databases", link: "/deploy/DATABASES" },
          { text: "Monitor", link: "/deploy/MONITOR" },
          { text: "Reliability: failures, soak, load", link: "/deploy/RELIABILITY" },
          { text: "Licence review", link: "/deploy/LICENSE_REVIEW" },
        ],
      },
      {
        text: "Share",
        collapsed: true,
        items: [
          { text: "Use the HTTP API", link: "/guide/api-usage" },
          { text: "Accounts, library, sharing, export", link: "/guide/sharing" },
        ],
      },
      {
        text: "Examples",
        collapsed: true,
        items: [
          { text: "All examples", link: "/tutorials/" },
          { text: "Grover search", link: "/tutorials/grover" },
          { text: "Your own oracle", link: "/tutorials/custom-oracle" },
          { text: "Measure, then bridge", link: "/tutorials/bridge" },
          { text: "VQC → Grover", link: "/tutorials/vqc-grover" },
          { text: "QML workflows", link: "/tutorials/qml" },
          { text: "Shor factors 15", link: "/tutorials/shor" },
          { text: "Group a composite", link: "/tutorials/composite" },
          { text: "Feed-forward", link: "/tutorials/feed-forward" },
          { text: "Same graph, other SDK", link: "/tutorials/sdk-parity" },
        ],
      },
      {
        text: "Interactive",
        collapsed: true,
        items: [
          { text: "API playground", link: "/playground/" },
          { text: "Circuit lab", link: "/playground/circuits" },
          { text: "Node and port explorer", link: "/playground/nodes" },
          { text: "Cost calculator", link: "/playground/costs" },
        ],
      },
      {
        text: "API Reference",
        collapsed: true,
        items: [
          { text: "HTTP API", link: "/reference/api" },
          { text: "CLI (qstudio)", link: "/reference/cli" },
          { text: "Graph JSON format", link: "/reference/graph-format" },
          { text: ".qgraph.yaml", link: "/reference/qgraph-yaml" },
          { text: "IR", link: "/reference/ir" },
          { text: "Error codes", link: "/reference/errors" },
          { text: "Limits and quotas", link: "/reference/limits" },
          { text: "Port types and rules", link: "/reference/ports" },
          { text: "Backends", link: "/reference/backends" },
          { text: "Classical contract", link: "/CLASSICAL_CONTRACT" },
          { text: "Configuration", link: "/reference/configuration" },
          { text: "Keyboard and mouse", link: "/reference/controls" },
          { text: "Add your own node", link: "/architecture/extending" },
        ],
      },
      {
        text: "Troubleshooting",
        collapsed: true,
        items: [
          { text: "Common problems", link: "/project/troubleshooting" },
          { text: "FAQ", link: "/guide/faq" },
          { text: "Glossary", link: "/guide/glossary" },
          { text: "Limits and known gaps", link: "/project/limits" },
        ],
      },
      {
        text: "Project",
        collapsed: true,
        items: [
          { text: "Release notes (draft)", link: "/release/RELEASE_NOTES_rc1_DRAFT" },
          { text: "Feature disposition", link: "/release/FEATURE_DISPOSITION" },
          { text: "Known issues", link: "/release/KNOWN_ISSUES" },
          { text: "Compatibility and deprecation", link: "/release/COMPATIBILITY" },
          { text: "Targets and status (history)", link: "/project/status" },
          { text: "Benchmarks", link: "/BENCHMARKS" },
          { text: "Scale (load test)", link: "/SCALE" },
          { text: "Threat model", link: "/THREAT_MODEL" },
          { text: "MENOS issues found", link: "/menos_issues" },
          { text: "State of the platform (1.6, history)", link: "/STATE_OF_THE_PLATFORM" },
          { text: "Plan: Phase 1.6", link: "/PLAN_1_6" },
          { text: "Plan: Phase 1.7", link: "/PLAN_1_7" },
          { text: "Plan: Phase 1.8", link: "/PLAN_1_8" },
          { text: "Plan: Phase 1.9", link: "/PLAN_1_9" },
          { text: "Develop and test", link: "/project/development" },
          { text: "Design notes", link: "/project/notes" },
        ],
      },
    ],
    search: { provider: "local" },
    outline: { level: [2, 3], label: "On this page" },
    docFooter: { prev: "Previous", next: "Next" },
    footer: { message: `Qaulium Studio ${version}`, copyright: "© Qaulium AI" },
  },
});

// -- menus follow what is published --------------------------------------------------------------------------------
// A nav or sidebar entry whose page is excluded (internal, or self-host on the hosted edition) is dropped, and a
// group left empty with it: the link check fails the build on a link to a page that was not built.
function globRegex(glob: string): RegExp {
  const body = glob
    .split("**")
    .map((part) => part.split("*").map((s) => s.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join("[^/]*"))
    .join(".*");
  return new RegExp(`^${body}$`);
}
const excluded = (config.srcExclude ?? []).map(globRegex);
function pageOf(link: string): string | null {
  if (!link.startsWith("/")) return null; // external
  const path = link.split(/[#?]/)[0].replace(/^\//, "");
  if (path === "") return "index.md";
  return path.endsWith("/") ? `${path}index.md` : `${path}.md`;
}
/** Whether a link in the page at ``from`` (a source path such as "guide/x.md") points at a published page. */
function publishedHref(href: string, from: string): boolean {
  if (!href || /^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith("#") || href.startsWith("//")) return true;
  const [path] = href.split(/[#?]/);
  if (!path || path.startsWith("/api/") || /\.(png|svg|jpe?g|gif|webp|csv|json|txt|zip|pdf)$/i.test(path)) return true;
  let target: string;
  if (path.startsWith("/")) target = path.replace(/^\//, "");
  else {
    const parts = from.split("/").slice(0, -1);
    for (const seg of path.split("/")) {
      if (seg === "..") parts.pop();
      else if (seg !== "." && seg !== "") parts.push(seg);
    }
    target = parts.join("/") + (path.endsWith("/") ? "/" : "");
  }
  const page = target === "" || target.endsWith("/") ? `${target}index.md` : target.endsWith(".md") ? target : target.endsWith(".html") ? target.replace(/\.html$/, ".md") : `${target}.md`;
  return !excluded.some((rx) => rx.test(page));
}
function published(link: string | undefined): boolean {
  const page = link ? pageOf(link) : null;
  return page === null || !excluded.some((rx) => rx.test(page));
}
type Item = { link?: string; items?: Item[]; [k: string]: unknown };
function prune(items: Item[]): Item[] {
  return items
    .map((it) => (it.items ? { ...it, items: prune(it.items) } : it))
    .filter((it) => (it.items ? it.items.length > 0 : published(it.link)));
}
const theme = config.themeConfig as { nav?: Item[]; sidebar?: Item[] };
if (theme.nav) theme.nav = prune(theme.nav);
if (theme.sidebar) theme.sidebar = prune(theme.sidebar);

export default config;
