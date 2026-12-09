import emblem from "@/assets/brand/qaulium-q-256.png";
import { ShortcutsDialog } from "@/components/notebook/shortcuts-dialog";
import { ProjectTrashDialog } from "@/components/studio/project-trash-dialog";
import { QauliumLogo } from "@/components/ui/qaulium-logo";
import type { Account } from "@/hooks/use-account";
import { useBatteries } from "@/hooks/use-batteries";
import { appSettings } from "@/lib/api/app-settings";
import { projectsApi } from "@/lib/api/projects";
import { cn } from "@/lib/cn";
import {
  activeExtensionTheme,
  clearExtensionTheme,
} from "@/lib/extension-themes";
import type { ThemeChoice } from "@/lib/theme";
import {
  Archive,
  BookOpen,
  Compass,
  Database,
  Github,
  History,
  Keyboard,
  Lightbulb,
  type LucideIcon,
  LogOut,
  Monitor,
  Moon,
  Store,
  Sun,
  Terminal,
  Trash2,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

/** The docs site: the copy the web server serves at /docs/. */
export const DOCS_URL = "/docs/";

export type ThemeControl = {
  choice: ThemeChoice;
  choose: (c: ThemeChoice) => void;
};

/**
 * What lives inside a project. The start screen has no project open, so each opens its guide; inside
 * a project the same things sit on the workspace's activity rail.
 */
const IN_A_PROJECT = [
  {
    icon: Database,
    label: "Datasets",
    page: "datasets",
    what: "Upload, preview and version the data a workflow reads.",
  },
  {
    icon: Store,
    label: "Marketplace",
    page: "marketplace",
    what: "Components and workflows other people shared.",
  },
  {
    icon: Archive,
    label: "Artifacts",
    page: "artifacts",
    what: "Results, models and files your runs kept.",
  },
  {
    icon: History,
    label: "Run history",
    page: "history",
    what: "Every run, its preview, a compare view and the debugger.",
  },
] as const;

/** The guide pages worth a first visit, in the order a newcomer reads them. */
const LEARN = [
  {
    icon: Compass,
    label: "Take the tour",
    page: "tour",
    what: "Every screen, in the order you meet it.",
  },
  {
    icon: Lightbulb,
    label: "Getting started",
    page: "getting-started",
    what: "A project, an example, a first run.",
  },
  {
    icon: BookOpen,
    label: "Concepts",
    page: "concepts",
    what: "Ports, blocks, stages and backends, defined.",
  },
] as const;

/** The command that lists every `qstudio` command; the CLI comes with the workspace. */
export const CLI_COMMAND = "uv run qstudio --help";

/** Who this window shows, once the choice is made: the name, how they signed in. */
export function whoIs(
  account: Account,
): { name: string; via: string; github: boolean } | null {
  const me = account.me;
  if (!me || account.status !== "signed-in") return null;
  if (me.provider === "github")
    return {
      name: me.user.name ?? me.user.email ?? "GitHub account",
      via: "Signed in with GitHub",
      github: true,
    };
  return { name: "Local user", via: "This computer", github: false };
}

/**
 * The start screen's left column, the shell's own side bar: the emblem and the name, who is signed
 * in (the battery level when metering is on, Sign out, and Sign in with GitHub when the server
 * offers it to the local user), where to go (the documentation, the Trash), what lives in a project
 * (each opens its guide), tools (the CLI command, the keyboard shortcuts), the guide pages to read
 * first, the theme, and at the foot what this copy is and whether its
 * server answers. Every value comes from the running server; one it cannot give says so. On a
 * narrow screen the same things sit in one row across the top.
 */
export function WelcomeSidebar({
  account,
  theme,
  projects,
  onRestored,
  className,
}: {
  account: Account;
  theme?: ThemeControl;
  /** The project list: the Trash count is re-read when it changes. */
  projects: unknown[];
  onRestored: () => void;
  className?: string;
}) {
  const who = whoIs(account);
  const signedIn = account.status === "signed-in";
  const offline = account.status === "offline";
  const loading = account.status === "loading";
  const [trashed, setTrashed] = useState(0);
  const [trashOpen, setTrashOpen] = useState(false);
  const [version, setVersion] = useState<string | null>(null);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const me = account.me;
  const metered = useBatteries(
    signedIn && me?.batteries ? `${me.org_id}` : null,
  );
  const battery = metered.status?.enabled ? metered.status : null;

  useEffect(() => {
    if (!copied) return;
    const t = window.setTimeout(() => setCopied(false), 1600);
    return () => window.clearTimeout(t);
  }, [copied]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read when the project list changes
  useEffect(() => {
    if (!signedIn) {
      setTrashed(0);
      return;
    }
    let live = true;
    projectsApi
      .list(true)
      .then((rows) => live && setTrashed(rows.length))
      .catch(() => live && setTrashed(0));
    return () => {
      live = false;
    };
  }, [signedIn, projects]);

  useEffect(() => {
    if (offline || loading) return;
    let live = true;
    appSettings
      .about()
      .then((a) => {
        if (live && typeof a.version === "string") setVersion(a.version);
      })
      .catch(() => live && setVersion(null));
    return () => {
      live = false;
    };
  }, [offline, loading]);

  return (
    <aside
      aria-label="Account and settings"
      className={cn(
        "flex flex-row flex-wrap items-center gap-x-6 gap-y-3 bg-panel px-4 py-3",
        "xl:flex-col xl:flex-nowrap xl:items-stretch xl:gap-5 xl:px-3 xl:py-5",
        className,
      )}
    >
      <div className="flex items-center gap-2.5 xl:px-2">
        <img
          src={emblem}
          alt=""
          width={28}
          height={28}
          className="h-7 w-7 rounded-[7px]"
        />
        <QauliumLogo />
      </div>

      <Section label="Account">
        {who ? (
          <>
            <div className="flex flex-col pr-2 leading-tight xl:px-2 xl:pb-1">
              <span className="max-w-[22ch] truncate text-body-sm text-foreground">
                {who.name}
              </span>
              <span className="text-caption text-faint">{who.via}</span>
            </div>
            {battery ? (
              <a
                href={`${DOCS_URL}guide/batteries`}
                target="_blank"
                rel="noopener noreferrer"
                title="What batteries pay for, and how they recharge"
                className="flex flex-col gap-1 rounded-md px-2 py-1.5 no-underline transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring xl:w-full"
              >
                <span className="flex items-baseline justify-between gap-3 text-caption">
                  <span className="text-muted-foreground">Batteries</span>
                  <span className="font-mono text-foreground">
                    {Math.floor(battery.level)}
                  </span>
                </span>
                <span
                  role="meter"
                  aria-label="Battery level"
                  aria-valuemin={0}
                  aria-valuemax={battery.plan.recharge}
                  aria-valuenow={Math.floor(battery.level)}
                  className="block h-1 w-full overflow-hidden rounded-full bg-panel-raised"
                >
                  <span
                    className={cn(
                      "block h-full rounded-full",
                      battery.low ? "bg-status-error" : "bg-accent",
                    )}
                    style={{
                      width: `${Math.min(100, (100 * battery.level) / Math.max(1, battery.plan.recharge))}%`,
                    }}
                  />
                </span>
                <span className="text-caption text-faint">
                  {battery.plan.name} plan, {battery.plan.recharge} a period
                </span>
              </a>
            ) : null}
            {!who.github && account.config?.github ? (
              <SideLink icon={Github} onClick={account.signInWithGitHub}>
                Sign in with GitHub
              </SideLink>
            ) : null}
            <SideLink icon={LogOut} onClick={() => void account.signOut()}>
              Sign out
            </SideLink>
          </>
        ) : (
          <p className="m-0 text-caption text-faint xl:px-2">
            {offline
              ? "Server not reachable"
              : loading
                ? "Reaching the server…"
                : "Not signed in"}
          </p>
        )}
      </Section>

      <Section label="Go to">
        <SideLink icon={BookOpen} href={DOCS_URL}>
          Documentation
        </SideLink>
        {signedIn && trashed > 0 ? (
          <SideLink icon={Trash2} onClick={() => setTrashOpen(true)}>
            Deleted projects ({trashed})
          </SideLink>
        ) : null}
      </Section>

      <Section label="In a project">
        {IN_A_PROJECT.map(({ icon, label, page, what }) => (
          <SideLink
            key={page}
            icon={icon}
            href={`${DOCS_URL}guide/${page}`}
            title={`${what} Opens the guide; inside a project it is on the left rail.`}
          >
            {label}
          </SideLink>
        ))}
      </Section>

      <Section label="Tools">
        <SideLink
          icon={Terminal}
          title={`Copies ${CLI_COMMAND}: every qstudio command, from a terminal in this install.`}
          onClick={() => {
            void navigator.clipboard
              ?.writeText(CLI_COMMAND)
              .then(() => setCopied(true))
              .catch(() => undefined);
          }}
        >
          {copied ? "Command copied" : "Command-line tool"}
        </SideLink>
        <SideLink
          icon={Keyboard}
          title="The notebook's keys"
          onClick={() => setShortcutsOpen(true)}
        >
          Keyboard shortcuts
        </SideLink>
      </Section>

      <Section label="Learn">
        {LEARN.map(({ icon, label, page, what }) => (
          <SideLink
            key={page}
            icon={icon}
            href={`${DOCS_URL}guide/${page}`}
            title={what}
          >
            {label}
          </SideLink>
        ))}
      </Section>

      {theme ? (
        <Section label="Theme">
          <ThemeSwitch theme={theme} />
        </Section>
      ) : null}

      <dl className="m-0 flex flex-row items-center gap-x-4 gap-y-1 text-caption text-faint xl:mt-auto xl:flex-col xl:items-start xl:px-2">
        <div className="flex items-center gap-1.5">
          <dt className="sr-only">Server</dt>
          <span
            aria-hidden="true"
            className={cn(
              "h-1.5 w-1.5 shrink-0 rounded-full",
              offline
                ? "bg-status-error"
                : loading
                  ? "bg-faint"
                  : "bg-status-ok",
            )}
          />
          <dd className="m-0">
            {offline
              ? "Server not reachable"
              : loading
                ? "Reaching the server…"
                : "Server reachable"}
          </dd>
        </div>
        <div>
          <dt className="sr-only">Version</dt>
          <dd className="m-0 font-mono">
            {version
              ? `Version ${version}`
              : offline || loading
                ? "Version not available"
                : "Reading the version…"}
          </dd>
        </div>
      </dl>

      <ShortcutsDialog
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
      />
      <ProjectTrashDialog
        open={trashOpen}
        onOpenChange={setTrashOpen}
        onRestored={onRestored}
      />
    </aside>
  );
}

function Section({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-label={label}
      className="flex flex-row flex-wrap items-center gap-1 xl:flex-col xl:items-stretch xl:gap-0.5"
    >
      <h2 className="m-0 hidden text-caption font-medium text-faint xl:mb-1 xl:block xl:px-2">
        {label}
      </h2>
      {children}
    </section>
  );
}

function SideLink({
  icon: Icon,
  href,
  onClick,
  title,
  children,
}: {
  icon: LucideIcon;
  href?: string;
  onClick?: () => void;
  title?: string;
  children: ReactNode;
}) {
  const cls =
    "flex h-7 items-center gap-2 rounded-md px-2 text-body-sm text-muted-foreground no-underline transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring xl:w-full";
  const inner = (
    <>
      <Icon
        className="h-3.5 w-3.5 shrink-0"
        strokeWidth={1.5}
        aria-hidden="true"
      />
      <span className="truncate">{children}</span>
    </>
  );
  return href ? (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      title={title}
      className={cls}
    >
      {inner}
    </a>
  ) : (
    <button type="button" onClick={onClick} title={title} className={cls}>
      {inner}
    </button>
  );
}

const THEMES: { value: ThemeChoice; label: string; icon: LucideIcon }[] = [
  { value: "system", label: "System", icon: Monitor },
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
];

/** System / Light / Dark. A colour theme from an extension (Settings) shows none of them as on. */
function ThemeSwitch({ theme }: { theme: ThemeControl }) {
  const extension = activeExtensionTheme() !== null;
  return (
    <fieldset
      aria-label="Theme"
      className="m-0 flex gap-0.5 border-0 p-0 xl:px-2"
    >
      {THEMES.map(({ value, label, icon: Icon }) => {
        const on = theme.choice === value && !extension;
        return (
          <button
            key={value}
            type="button"
            aria-pressed={on}
            aria-label={label}
            title={label}
            onClick={() => {
              clearExtensionTheme();
              theme.choose(value);
            }}
            className={cn(
              "flex h-7 w-7 items-center justify-center rounded-md transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              on
                ? "bg-panel-raised text-foreground"
                : "text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground",
            )}
          >
            <Icon className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
          </button>
        );
      })}
    </fieldset>
  );
}
