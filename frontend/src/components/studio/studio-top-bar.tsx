import { BatteryWidget } from "@/components/batteries/battery-widget";
import { ProfileMark } from "@/components/batteries/profile-mark";
import { ProjectTrashDialog } from "@/components/studio/project-trash-dialog";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { QauliumLogo } from "@/components/ui/qaulium-logo";
import {
  type EditActions,
  EditMenu,
  type GoActions,
  GoMenu,
  type HelpActions,
  HelpMenu,
  type RunActions,
  RunMenu,
} from "@/components/studio/top-menus";
import { ViewMenu, type ViewActions } from "@/components/studio/view-menu";
import { MOD } from "@/lib/commands";
import { useContributions } from "@/lib/contributions";
import { useExtensionThemes } from "@/lib/extension-themes";
import type { ThemeChoice } from "@/lib/theme";
import type { Account } from "@/hooks/use-account";
import type { ProjectEntry } from "@/types";
import type { Batteries } from "@/hooks/use-batteries";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import {
  ChevronDown,
  Github,
  LogOut,
  Search,
  Sparkles,
  UserRound,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";

/** What the File menu acts on. Workflow actions need an open workflow. */
export type FileActions = {
  activeWorkflow: { id: string; name: string } | null;
  savedAt: Date | null;
  /** Why the last save did not reach the platform (it is retried), or false. */
  saveFailed: string | false;
  onNew: () => void;
  onOpenFile: (file: File) => Promise<string | null>;
  onSaveFile: (id: string) => void;
  onDuplicate: (id: string) => void;
  onRename: (id: string, name: string) => void;
  onDelete: (id: string) => void;
  onBrowseTemplates: () => void;
  onShare: (
    id: string,
  ) => Promise<{ url: string; withResults: boolean; note?: string }>;
  onExport: (id: string, format: ExportFormat) => Promise<string[]>;
};

export type ExportFormat =
  | "qgraph"
  | "qiskit"
  | "pennylane"
  | "qasm3"
  | "notebook";

/** A File-menu action requested from elsewhere (the command palette). */
export type FileSignal = {
  action: "open" | "share" | "rename" | "delete" | "export";
  format?: ExportFormat;
  n: number;
};

export const EXPORTS: { format: ExportFormat; label: string }[] = [
  { format: "qgraph", label: "Graph (.qgraph.yaml)" },
  { format: "qiskit", label: "Qiskit script (.py)" },
  { format: "pennylane", label: "PennyLane script (.py)" },
  { format: "qasm3", label: "OpenQASM 3 (.qasm)" },
  { format: "notebook", label: "Jupyter notebook (.ipynb)" },
];

/** The account's projects, for the switcher (real projects only). */
export type ProjectSwitch = {
  list: ProjectEntry[];
  open: (id: string) => void;
  create: () => void;
  /** Soft delete (the Trash), with Undo. */
  remove: (id: string) => Promise<void>;
  /** A project came back from the Trash: re-read the list. */
  restored: (id: string) => void;
};

/**
 * 40px application bar. Controls are grouped into rounded capsules floating on
 * the window ground — 28px tall, 8px radius, measured from the reference.
 * Every control here does something.
 */
export function StudioTopBar({
  projectName,
  onRenameProject,
  onCloseProject,
  projects,
  projectId,
  file,
  batteries,
  onOpenBatteries,
  fileSignal,
  view,
  edit: editActions,
  go,
  run,
  help,
  onSearch,
  aiden,
}: {
  /** Aiden's button at the right end: opens (or closes) Aiden's panel. */
  aiden?: { open: boolean; toggle: () => void };
  /** Edit, Go, Run and Help beside File and View; absent, the bar shows File and View only. */
  edit?: EditActions;
  go?: GoActions;
  run?: RunActions;
  help?: HelpActions;
  /** The search box in the middle: opens the command palette. */
  onSearch?: () => void;
  /** The View menu's actions (Settings, the bottom panel, About). */
  view: ViewActions;
  projectName: string;
  batteries: Batteries;
  onOpenBatteries: () => void;
  fileSignal?: FileSignal | null;
  onRenameProject: (name: string) => void;
  onCloseProject: () => void;
  projects?: ProjectSwitch;
  projectId?: string;
  file: FileActions;
}) {
  const [renaming, setRenaming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [trashOpen, setTrashOpen] = useState(false);
  const others = (projects?.list ?? []).filter((p) => p.id !== projectId);
  return (
    <header className="relative flex h-topbar shrink-0 items-center gap-3 bg-background pl-3 pr-2">
      <button
        type="button"
        onClick={onCloseProject}
        title="Home"
        aria-label="Qaulium Studio: go to the home page"
        className="hidden rounded-md px-1 transition-opacity hover:opacity-80 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring sm:inline-flex"
      >
        <QauliumLogo />
      </button>

      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            title={projectName}
            className="flex h-7 min-w-0 max-w-[17rem] shrink items-center gap-1.5 rounded-lg bg-panel px-2.5 text-[13px] text-foreground transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-[3px] bg-accent text-[8px] font-bold text-accent-foreground">
              QS
            </span>
            <span className="truncate">{projectName}</span>
            <ChevronDown
              className="h-3 w-3 shrink-0 text-faint"
              aria-hidden="true"
            />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent className="min-w-[14rem]">
          {others.length ? (
            <>
              <DropdownMenuLabel>Switch to</DropdownMenuLabel>
              {others.slice(0, 12).map((p) => (
                <DropdownMenuItem
                  key={p.id}
                  onSelect={() => projects?.open(p.id)}
                >
                  <span className="truncate">{p.name}</span>
                </DropdownMenuItem>
              ))}
              {others.length > 12 ? (
                <DropdownMenuItem onSelect={onCloseProject}>
                  All projects…
                </DropdownMenuItem>
              ) : null}
              <DropdownMenuSeparator />
            </>
          ) : null}
          {projects ? (
            <DropdownMenuItem onSelect={projects.create}>
              New project…
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuItem onSelect={() => setRenaming(true)}>
            Rename project…
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={onCloseProject}>
            Close project
          </DropdownMenuItem>
          {projects ? (
            <DropdownMenuItem
              data-control="project-trash-open"
              onSelect={() => setTrashOpen(true)}
            >
              Deleted projects…
            </DropdownMenuItem>
          ) : null}
          {projects && projectId ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => setDeleting(true)}>
                <span className="text-status-error">Delete project…</span>
              </DropdownMenuItem>
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
      {projects ? (
        <ProjectTrashDialog
          open={trashOpen}
          onOpenChange={setTrashOpen}
          onRestored={projects.restored}
        />
      ) : null}
      <DeleteProjectDialog
        open={deleting}
        name={projectName}
        onClose={() => setDeleting(false)}
        onConfirm={() => {
          setDeleting(false);
          if (projects && projectId) void projects.remove(projectId);
        }}
      />
      <NameDialog
        title="Rename project"
        open={renaming}
        initial={projectName}
        onClose={() => setRenaming(false)}
        onSubmit={(name) => {
          onRenameProject(name);
          setRenaming(false);
        }}
      />

      <Capsule>
        <nav aria-label="Menu" className="flex items-center gap-3.5">
          <FileMenu {...file} signal={fileSignal ?? null} />
          {editActions ? <EditMenu {...editActions} /> : null}
          <ViewMenu {...view} />
          {go ? <GoMenu {...go} /> : null}
          {run ? <RunMenu {...run} /> : null}
          {help ? <HelpMenu {...help} /> : null}
        </nav>
      </Capsule>

      {onSearch ? (
        <button
          type="button"
          onClick={onSearch}
          aria-label="Search Qaulium Studio: commands, workflows, nodes, settings"
          aria-keyshortcuts="Control+Shift+P Meta+Shift+P"
          className="absolute left-1/2 hidden h-7 w-[22rem] -translate-x-1/2 items-center gap-2 rounded-lg bg-panel px-2.5 text-[12.5px] text-faint transition-colors hover:text-muted-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring md:flex"
        >
          <Search
            className="h-3.5 w-3.5 shrink-0"
            strokeWidth={1.5}
            aria-hidden="true"
          />
          <span className="min-w-0 flex-1 truncate text-left">
            Search Qaulium Studio
          </span>
          <kbd className="shrink-0 font-mono text-[10.5px] text-faint">
            {MOD}+Shift+P
          </kbd>
        </button>
      ) : null}

      <div className="ml-auto flex shrink-0 items-center gap-2">
        {aiden ? (
          <button
            type="button"
            data-control="topbar-aiden"
            aria-pressed={aiden.open}
            onClick={aiden.toggle}
            title={aiden.open ? "Close Aiden" : "Open Aiden"}
            className={cn(
              "flex h-7 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] font-medium transition-colors",
              "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              aiden.open
                ? "bg-tab-active text-foreground"
                : "bg-panel text-muted-foreground hover:bg-panel-raised hover:text-foreground",
            )}
          >
            <Sparkles
              className="h-3.5 w-3.5 text-accent"
              strokeWidth={1.5}
              aria-hidden="true"
            />
            Aiden
          </button>
        ) : null}
        <BatteryWidget batteries={batteries} onOpen={onOpenBatteries} />
      </div>
    </header>
  );
}

/** The one definition of a top-bar capsule: 28px tall, 8px radius, panel fill. */
function Capsule({
  className,
  children,
}: {
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      className={cn(
        "flex h-7 shrink-0 items-center rounded-lg bg-panel px-2.5",
        className,
      )}
    >
      {children}
    </div>
  );
}

const MENU_TRIGGER =
  "shrink-0 text-[13px] text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

/** New / Open / Save / Duplicate / Rename / Delete for workflows. */
function FileMenu({
  activeWorkflow,
  onNew,
  onOpenFile,
  onSaveFile,
  onDuplicate,
  onRename,
  onDelete,
  onBrowseTemplates,
  onShare,
  onExport,
  signal,
}: FileActions & { signal: FileSignal | null }) {
  const input = useRef<HTMLInputElement>(null);
  const sendTo = useContributions("menu:sendTo");
  const [notice, setNotice] = useState<string | null>(null);
  const [noticeTitle, setNoticeTitle] = useState("Open file");
  const [shared, setShared] = useState<{
    url: string;
    withResults: boolean;
    note?: string;
  } | null>(null);
  const [copied, setCopied] = useState(false);
  const [flash, setFlash] = useState<string | null>(null);
  const flashTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(flashTimer.current), []);
  const say = (title: string, text: string) => {
    setNoticeTitle(title);
    setNotice(text);
  };
  const share = async () => {
    if (!id) return;
    try {
      setCopied(false);
      setShared(await onShare(id));
    } catch (e) {
      say("Share", `Could not share: ${(e as Error).message}`);
    }
  };
  const exportAs = async (format: ExportFormat) => {
    if (!id) return;
    try {
      const files = await onExport(id, format);
      // A finished download needs no reply: say it in passing, without a dialog.
      setFlash(`Downloaded ${files.join(", ")}`);
      window.clearTimeout(flashTimer.current);
      flashTimer.current = window.setTimeout(() => setFlash(null), 5000);
    } catch (e) {
      say("Export", `Could not export: ${(e as Error).message}`);
    }
  };

  // Actions requested by the command palette reuse this menu's dialogs.
  const handled = useRef(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs per signal
  useEffect(() => {
    if (!signal || signal.n === handled.current) return;
    handled.current = signal.n;
    if (signal.action === "open") input.current?.click();
    else if (signal.action === "share") share();
    else if (signal.action === "rename" && id) setRenaming(true);
    else if (signal.action === "delete" && id) setConfirmDelete(true);
    else if (signal.action === "export" && signal.format)
      exportAs(signal.format);
  }, [signal]);
  const [renaming, setRenaming] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const id = activeWorkflow?.id;

  return (
    <>
      <output
        aria-live="polite"
        className="order-last ml-2 max-w-[22rem] truncate font-mono text-[11px] text-faint"
      >
        {flash}
      </output>
      {/* Non-modal so the dialogs it opens get pointer events back. */}
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <button type="button" className={MENU_TRIGGER}>
            File
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent className="min-w-[14rem]">
          <DropdownMenuItem onSelect={onNew}>New workflow</DropdownMenuItem>
          <DropdownMenuItem onSelect={() => input.current?.click()}>
            Open file…
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>
            {activeWorkflow ? activeWorkflow.name : "No workflow open"}
          </DropdownMenuLabel>
          <DropdownMenuItem
            disabled={!id}
            onSelect={() => id && onSaveFile(id)}
          >
            Save to file
          </DropdownMenuItem>
          <DropdownMenuItem
            disabled={!id}
            onSelect={() => id && onDuplicate(id)}
          >
            Duplicate
          </DropdownMenuItem>
          <DropdownMenuItem disabled={!id} onSelect={() => setRenaming(true)}>
            Rename…
          </DropdownMenuItem>
          <DropdownMenuItem
            disabled={!id}
            onSelect={() => setConfirmDelete(true)}
          >
            Delete…
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem disabled={!id} onSelect={share}>
            Share link…
          </DropdownMenuItem>
          {EXPORTS.map((x) => (
            <DropdownMenuItem
              key={x.format}
              disabled={!id}
              onSelect={() => exportAs(x.format)}
            >
              Export · {x.label}
            </DropdownMenuItem>
          ))}
          {sendTo.length ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuLabel>Send workflow to</DropdownMenuLabel>
              {sendTo.map((c) => (
                <DropdownMenuItem
                  key={c.id}
                  disabled={!id}
                  onSelect={() => c.run?.()}
                >
                  {c.label}
                </DropdownMenuItem>
              ))}
            </>
          ) : null}
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={onBrowseTemplates}>
            Browse templates…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      <input
        ref={input}
        type="file"
        accept=".json,application/json"
        className="hidden"
        onChange={async (event) => {
          const chosen = event.target.files?.[0];
          event.target.value = "";
          if (chosen) {
            setNoticeTitle("Open file");
            setNotice(await onOpenFile(chosen));
          }
        }}
      />

      <NameDialog
        title="Rename workflow"
        open={renaming}
        initial={activeWorkflow?.name ?? ""}
        onClose={() => setRenaming(false)}
        onSubmit={(name) => {
          if (id) onRename(id, name);
          setRenaming(false);
        }}
      />

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent className="h-fit w-[22rem] gap-3 p-4" hideClose>
          <DialogTitle className="text-[14px] font-medium">
            Delete “{activeWorkflow?.name}”?
          </DialogTitle>
          <p className="text-[12px] text-muted-foreground">
            It moves to the project's Trash, where it can be restored for 30
            days.
          </p>
          <div className="flex justify-end gap-2">
            <DialogButton onClick={() => setConfirmDelete(false)}>
              Cancel
            </DialogButton>
            <DialogButton
              danger
              onClick={() => {
                if (id) onDelete(id);
                setConfirmDelete(false);
              }}
            >
              Delete
            </DialogButton>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={!!notice} onOpenChange={(open) => !open && setNotice(null)}>
        <DialogContent className="h-fit w-[26rem] gap-3 p-4">
          <DialogTitle className="text-[14px] font-medium">
            {noticeTitle}
          </DialogTitle>
          <p className="pr-6 text-[12px] text-muted-foreground">{notice}</p>
        </DialogContent>
      </Dialog>

      <Dialog open={!!shared} onOpenChange={(open) => !open && setShared(null)}>
        <DialogContent className="h-fit w-[30rem] gap-3 p-4">
          <DialogTitle className="text-[14px] font-medium">
            Read-only link
          </DialogTitle>
          <p className="pr-6 text-[12px] text-muted-foreground">
            Anyone with this link can view “{activeWorkflow?.name}” as it is now
            {shared?.withResults ? ", with its latest run's results," : ""} and
            fork a copy into their own account. Later edits are not shared;
            share again for a new link.
          </p>
          {shared?.note ? (
            <p className="text-[12px] text-faint">{shared.note}</p>
          ) : null}
          <div className="flex gap-2">
            <input
              readOnly
              aria-label="Share link"
              value={shared?.url ?? ""}
              onFocus={(e) => e.currentTarget.select()}
              className="h-8 min-w-0 flex-1 rounded-md border border-ink/10 bg-background px-2 font-mono text-[11.5px] text-foreground"
            />
            <DialogButton
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(shared?.url ?? "");
                  setCopied(true);
                } catch {
                  setCopied(false);
                }
              }}
            >
              {copied ? "Copied" : "Copy"}
            </DialogButton>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

function NameDialog({
  title,
  open,
  initial,
  onClose,
  onSubmit,
}: {
  title: string;
  open: boolean;
  initial: string;
  onClose: () => void;
  onSubmit: (name: string) => void;
}) {
  const [value, setValue] = useState(initial);
  useEffect(() => {
    if (open) setValue(initial);
  }, [open, initial]);
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="h-fit w-[22rem] gap-3 p-4" hideClose>
        <DialogTitle className="text-[14px] font-medium">{title}</DialogTitle>
        <form
          className="flex flex-col gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (value.trim()) onSubmit(value);
          }}
        >
          <Input
            autoFocus
            aria-label="Name"
            value={value}
            onChange={(event) => setValue(event.target.value)}
          />
          <div className="flex justify-end gap-2">
            <DialogButton onClick={onClose}>Cancel</DialogButton>
            <DialogButton type="submit" disabled={!value.trim()}>
              Rename
            </DialogButton>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function DialogButton({
  children,
  danger,
  type = "button",
  disabled,
  onClick,
}: {
  children: ReactNode;
  danger?: boolean;
  type?: "button" | "submit";
  disabled?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      type={type}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "h-7 rounded-md px-3 text-[12px] transition-colors disabled:opacity-50",
        "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        danger
          ? "bg-status-error/90 text-status-error-foreground hover:bg-status-error"
          : "bg-panel-raised text-foreground hover:bg-ink/10",
      )}
    >
      {children}
    </button>
  );
}

/** System / Light / Dark, then the colour themes extensions offer; a check marks the active one. */
export function ThemeMenuItems({
  theme,
}: {
  theme: { choice: ThemeChoice; choose: (c: ThemeChoice) => void };
}) {
  const ext = useExtensionThemes();
  return (
    <>
      {(
        [
          ["system", "System"],
          ["light", "Light"],
          ["dark", "Dark"],
        ] as const
      ).map(([value, label]) => (
        <DropdownMenuItem
          key={value}
          checked={theme.choice === value && !ext.activeId}
          onSelect={() => {
            ext.choose(null);
            theme.choose(value);
          }}
        >
          {label}
        </DropdownMenuItem>
      ))}
      {ext.themes.map((t) => (
        <DropdownMenuItem
          key={t.id}
          checked={ext.activeId === t.id}
          onSelect={() => ext.choose(t.id)}
        >
          {t.title}
        </DropdownMenuItem>
      ))}
    </>
  );
}

/**
 * Who is signed in and which org is active. placement="rail" is the compact form for the left activity
 * rail (an icon button above Extensions whose menu opens to the right); the default is the labelled form.
 */
export function AccountMenu({
  account,
  onOpenBatteries,
  onOpenPlans,
  theme,
  placement = "top",
}: {
  account: Account;
  onOpenBatteries: () => void;
  onOpenPlans: () => void;
  theme: { choice: ThemeChoice; choose: (c: ThemeChoice) => void };
  placement?: "top" | "rail";
}) {
  const me = account.me;
  const [newTeam, setNewTeam] = useState(false);
  if (!me) return null;
  const active = me.orgs.find((o) => o.id === me.org_id);
  const github = me.provider === "github";
  const local = me.auth === "off" && !github;
  const rail = placement === "rail";
  const who = local
    ? "local user"
    : (me.user.email ?? me.user.name ?? "account");
  return (
    <>
      <NewTeamDialog
        open={newTeam}
        onOpenChange={setNewTeam}
        onCreated={(id) => {
          account.refresh();
          account.switchOrg(id);
        }}
      />
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label={rail ? `Account: ${who}` : undefined}
            data-control={rail ? "rail-account" : undefined}
            title={
              local
                ? "Signed in on this computer (local user)"
                : (me.user.email ?? "")
            }
            className={
              rail
                ? "flex h-8 w-8 shrink-0 items-center justify-center rounded-[9px] text-faint transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring data-[state=open]:bg-panel-raised data-[state=open]:text-foreground"
                : "flex h-7 max-w-[14rem] items-center gap-1.5 rounded-md px-1.5 text-[12px] text-muted-foreground transition-colors hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            }
          >
            {me.batteries &&
            me.profile &&
            (me.profile.badge || me.profile.ring) ? (
              <ProfileMark
                name={me.user.email ?? me.user.name ?? "?"}
                color={me.plan?.color ?? "#3FC1C9"}
                ring={me.profile.ring}
                badge={me.profile.badge}
                size={rail ? 17 : 16}
              />
            ) : (
              <UserRound
                className={
                  rail ? "h-[17px] w-[17px] shrink-0" : "h-3.5 w-3.5 shrink-0"
                }
                strokeWidth={rail ? 1.5 : 1.5}
                aria-hidden={rail ? "true" : undefined}
              />
            )}
            {rail ? null : (
              <>
                <span className="sr-only truncate sm:not-sr-only">
                  {local ? "local" : (me.user.email ?? me.user.name)}
                </span>
                {active && !active.personal ? (
                  <span className="truncate text-faint">· {active.name}</span>
                ) : null}
              </>
            )}
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          side={rail ? "right" : "bottom"}
          sideOffset={rail ? 10 : 6}
          align="end"
          className="min-w-[14rem]"
        >
          <DropdownMenuLabel>
            {local
              ? "Signed in on this computer (local user)"
              : github
                ? `Signed in with GitHub as ${me.user.name ?? me.user.email}`
                : `Signed in as ${me.user.email ?? me.user.name}`}
          </DropdownMenuLabel>
          {account.error ? (
            <DropdownMenuLabel className="normal-case tracking-normal text-red-500">
              {account.error}
            </DropdownMenuLabel>
          ) : null}
          {local && account.config?.github ? (
            <DropdownMenuItem onSelect={account.signInWithGitHub}>
              <Github className="mr-2 h-3.5 w-3.5" strokeWidth={1.5} />
              Sign in with GitHub
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuItem onSelect={() => void account.signOut()}>
            <LogOut className="mr-2 h-3.5 w-3.5" strokeWidth={1.5} />
            Sign out
          </DropdownMenuItem>
          {me.orgs.length > 1
            ? me.orgs.map((o) => (
                <DropdownMenuItem
                  key={o.id}
                  checked={o.id === me.org_id}
                  onSelect={() => account.switchOrg(o.id)}
                >
                  {o.personal ? "Personal" : o.name}
                </DropdownMenuItem>
              ))
            : null}
          <DropdownMenuSeparator />
          <DropdownMenuLabel>Theme</DropdownMenuLabel>
          <ThemeMenuItems theme={theme} />
          {me.batteries ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={onOpenBatteries}>
                Batteries and usage
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={onOpenPlans}>
                Plans and perks
                {me.plan ? (
                  <span className="ml-auto pl-3 text-faint">
                    {me.plan.name}
                  </span>
                ) : null}
              </DropdownMenuItem>
            </>
          ) : null}
          {!local ? (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => setNewTeam(true)}>
                New team or class…
              </DropdownMenuItem>
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
    </>
  );
}

/** Create a team or class workspace; its seat limit is shown before creating it. */
function NewTeamDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (orgId: string) => void;
}) {
  const [name, setName] = useState("");
  const [seats, setSeats] = useState<{ plan: string; seats: number } | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    setError(null);
    api
      .batteryConfig()
      .then((c) => {
        const plan = c.plans.plans[c.plans.default_plan];
        if (c.enabled && plan)
          setSeats({ plan: plan.name, seats: plan.perks.seats });
      })
      .catch(() => setSeats(null));
  }, [open]);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="h-fit w-[24rem] gap-3 p-4">
        <DialogTitle className="text-[14px] font-medium">
          New team or class
        </DialogTitle>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            setBusy(true);
            api
              .createOrg(name.trim())
              .then((org) => {
                onOpenChange(false);
                setName("");
                onCreated(org.id);
              })
              .catch((err: Error) => setError(err.message))
              .finally(() => setBusy(false));
          }}
        >
          <Input
            aria-label="Team or class name"
            placeholder="e.g. Quantum 101, Spring term"
            value={name}
            onChange={(e) => setName(e.target.value)}
            autoFocus
          />
          <p className="text-caption text-muted-foreground">
            {seats
              ? `A new workspace starts on the ${seats.plan} plan: ${seats.seats} seat${seats.seats === 1 ? "" : "s"}, you included. ${seats.seats <= 1 ? "Adding members needs a plan with more seats, assigned by a platform admin." : ""}`
              : "A separate workspace with its own runs, library, batteries and members."}
          </p>
          {error ? (
            <p className="text-caption text-port-params">{error}</p>
          ) : null}
          <button
            type="submit"
            disabled={busy || !name.trim()}
            className="h-8 w-fit rounded-md bg-foreground px-3 text-[13px] font-medium text-background disabled:opacity-50"
          >
            Create and switch to it
          </button>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Deleting a project asks for its name: it and its workflows go to the Trash (30 days). */
function DeleteProjectDialog({
  open,
  name,
  onClose,
  onConfirm,
}: {
  open: boolean;
  name: string;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const [typed, setTyped] = useState("");
  useEffect(() => {
    if (open) setTyped("");
  }, [open]);
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="h-fit w-[24rem] gap-3 p-4" hideClose>
        <DialogTitle className="text-[14px] font-medium">
          Delete “{name}”?
        </DialogTitle>
        <p className="text-[12.5px] text-muted-foreground">
          The project and its workflows move to the Trash and are removed for
          good after 30 days. Runs, datasets and artifacts stay. Type the
          project's name to confirm.
        </p>
        <form
          className="flex flex-col gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (typed === name) onConfirm();
          }}
        >
          <Input
            autoFocus
            aria-label="Project name to confirm"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
          <div className="flex justify-end gap-2">
            <DialogButton onClick={onClose}>Cancel</DialogButton>
            <DialogButton type="submit" disabled={typed !== name}>
              Delete project
            </DialogButton>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
