import emblem from "@/assets/brand/qaulium-q-256.png";
import { ProjectTrashDialog } from "@/components/studio/project-trash-dialog";
import { QauliumLogo } from "@/components/ui/qaulium-logo";
import type { Account } from "@/hooks/use-account";
import { appSettings } from "@/lib/api/app-settings";
import { projectsApi } from "@/lib/api/projects";
import { cn } from "@/lib/cn";
import {
  activeExtensionTheme,
  clearExtensionTheme,
} from "@/lib/extension-themes";
import type { ThemeChoice } from "@/lib/theme";
import {
  BookOpen,
  Github,
  type LucideIcon,
  LogOut,
  Monitor,
  Moon,
  Sun,
  Trash2,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

/** The docs site: the copy the web server serves at /docs/. */
export const DOCS_URL = "/docs/";

export type ThemeControl = {
  choice: ThemeChoice;
  choose: (c: ThemeChoice) => void;
};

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
 * in (with Sign out, and Sign in with GitHub when the server offers it to the local user), where to
 * go (the documentation, the Trash), the theme, and at the foot what this copy is and whether its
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
        "xl:flex-col xl:flex-nowrap xl:items-stretch xl:gap-7 xl:px-3 xl:py-5",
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
  children,
}: {
  icon: LucideIcon;
  href?: string;
  onClick?: () => void;
  children: ReactNode;
}) {
  const cls =
    "flex h-8 items-center gap-2 rounded-md px-2 text-body-sm text-muted-foreground no-underline transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring xl:w-full";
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
    <a href={href} target="_blank" rel="noopener noreferrer" className={cls}>
      {inner}
    </a>
  ) : (
    <button type="button" onClick={onClick} className={cls}>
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
            onClick={() => {
              clearExtensionTheme();
              theme.choose(value);
            }}
            className={cn(
              "flex h-7 flex-1 items-center justify-center gap-1.5 rounded-md px-2 text-caption transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              on
                ? "bg-panel-raised text-foreground"
                : "text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground",
            )}
          >
            <Icon
              className="h-3.5 w-3.5"
              strokeWidth={1.5}
              aria-hidden="true"
            />
            <span>{label}</span>
          </button>
        );
      })}
    </fieldset>
  );
}
